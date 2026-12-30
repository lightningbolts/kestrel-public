// K-46: the public bill page prints a version's text and shows the stored diffs (decision 0056).
// Core rows are written as the superuser, standing in for the normalizer and the text worker.
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { BillText } from "@/components/BillText";
import { VersionDiff } from "@/components/VersionDiff";
import { VersionPath } from "@/components/VersionPath";
import { billVersions, pickPair, pickVersion, versionText, type Version } from "@/lib/data/versions";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
const ids: Record<string, string> = {};

const SEC1 = "Sec. 1. RCW 59.12.040 is amended to read as follows:\nAny notice shall be served by certified mail.";
const SEC2 = "Sec. 2. This act takes effect July 1.\nNothing else changes.";

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  const bill = core.bills[0]!.id;
  for (const [i, label] of ["Original Bill", "Substitute"].entries()) {
    const r = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, version_date,
                                       text_sha256, text_object_key, page_count)
       values ($1, $2, $3, $4, $5, $6, '\\x00', $7, 2) returning id`,
      [bill, `t-${t}-${i}`, label, 10 + i, `https://example.test/${i}.pdf`, `2026-0${i + 1}-15`, `text/${t}-${i}.txt`],
    );
    ids[label] = r.rows[0]!.id;
  }
  const v = ids["Substitute"]!;
  await c.query(
    `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
     values ($1, 0, 'Sec. 1.', $2, 0, $3), ($1, 1, 'Sec. 2.', $4, $3 + 1, $3 + 1 + $5)`,
    [v, SEC1, SEC1.length, SEC2, SEC2.length],
  );
});

afterAll(async () => {
  await c.end();
  await cleanup(t);
});

const reader = () => ({ client: c });

describe("public bill text", () => {
  it("reads every section of a version in order", async () => {
    const text = await versionText(reader(), core.bills[0]!.id, ids["Substitute"]!);
    expect(text!.sections.map((s) => s.heading)).toEqual(["Sec. 1.", "Sec. 2."]);
    expect(text!.shownChars).toBe(text!.totalChars);
  });

  it("cuts a long version at a paragraph break and counts the rest", async () => {
    const bill = core.bills[0]!.id;
    const cut = await versionText(reader(), bill, ids["Substitute"]!, SEC1.length + 40);
    expect(cut!.sections.map((s) => s.body)).toEqual([SEC1, "Sec. 2. This act takes effect July 1."]);
    expect(cut!.totalChars).toBe(SEC1.length + SEC2.length);
    // No paragraph break within reach: the next section waits for the official text.
    const short = await versionText(reader(), bill, ids["Substitute"]!, SEC1.length + 10);
    expect(short!.sections).toHaveLength(1);
    expect(short!.shownChars).toBe(SEC1.length);
  });

  it("returns nothing for a version of another bill", async () => {
    expect(await versionText(reader(), core.bills[1]!.id, ids["Substitute"]!)).toBeNull();
  });

  it("prints the newest version with text unless the address names another", async () => {
    const versions = await billVersions(reader(), core.bills[0]!.id);
    expect(pickVersion(versions, null)!.label).toBe("Substitute");
    expect(pickVersion(versions, ids["Original Bill"])!.label).toBe("Original Bill");
    expect(pickVersion(versions, "00000000-0000-0000-0000-000000000000")!.label).toBe("Substitute");
  });

  it("renders the sections, a version switch, and the link to the rest", async () => {
    const versions = await billVersions(reader(), core.bills[0]!.id);
    const shown = pickVersion(versions, null);
    const text = await versionText(reader(), core.bills[0]!.id, shown!.id, SEC1.length);
    const html = renderToStaticMarkup(<BillText versions={versions} version={shown} text={text} />);
    // Each paragraph carries its clean-text offset, the anchor a cited summary opens (K-72).
    expect(html).toContain('<p id="at-53">Any notice shall be served by certified mail.</p>');
    // K-84: the version switch is the list of versions beside the text.
    const path = renderToStaticMarkup(
      <VersionPath
        href="/bills/wa/2025-26/1"
        versions={versions}
        shown={shown}
        pair={pickPair(versions)}
        steps={[]}
        keep={{ version: null, from: null, to: null }}
      />,
    );
    expect(path).toContain(`href="/bills/wa/2025-26/1?version=${ids["Original Bill"]}#text"`);
    expect(html).toContain("Read the rest in the official text");
    expect(html).not.toContain("Nothing else changes.");
    expect(html).toContain("From the bill text on the Legislature&#x27;s website");
  });

  it("says so when no version has text, and links to the source", () => {
    const v: Version = {
      id: "v1",
      label: "Introduced",
      note: null,
      versionDate: null,
      url: "https://example.test/v1.pdf",
      pageCount: null,
      hasText: false,
      fromScan: false,
    };
    const html = renderToStaticMarkup(<BillText versions={[v]} version={null} text={null} />);
    expect(html).toContain("The full text is not loaded yet.");
    expect(html).toContain('href="https://example.test/v1.pdf"');
    expect(renderToStaticMarkup(<BillText versions={[]} version={null} text={null} />)).toContain(
      "No text versions published yet.",
    );
  });

  it("offers only stored steps on the public page and never says a comparison is running", async () => {
    const versions = await billVersions(reader(), core.bills[0]!.id);
    const pair = pickPair(versions);
    const html = renderToStaticMarkup(
      <VersionDiff href="/b" versions={versions} pair={pair} diff={null} summaries={[]} queued={false} />,
    );
    expect(html).toContain("is available yet");
    expect(html).not.toContain("Reload the page");
    expect(html).not.toContain('name="from"');
  });

  it("keeps the chosen comparison when the reader picks a version, and the other way round", async () => {
    const versions = await billVersions(reader(), core.bills[0]!.id);
    const [a, b] = [ids["Original Bill"]!, ids["Substitute"]!];
    const steps = [{ fromId: a, toId: b, wordsAdded: 3, wordsRemoved: 1 }];
    const text = renderToStaticMarkup(
      <VersionPath
        href="/b"
        versions={versions}
        shown={pickVersion(versions, null)}
        pair={pickPair(versions)}
        steps={steps}
        keep={{ version: null, from: a, to: b }}
      />,
    );
    expect(text).toContain(`href="/b?from=${a}&amp;to=${b}&amp;version=${a}#text"`);
    const diff = renderToStaticMarkup(
      <VersionPath
        href="/b"
        versions={versions}
        shown={pickVersion(versions, a)}
        pair={pickPair(versions)}
        steps={steps}
        keep={{ version: a, from: null, to: null }}
      />,
    );
    expect(diff).toContain(`href="/b?version=${a}&amp;from=${a}&amp;to=${b}#diff"`);
  });
});
