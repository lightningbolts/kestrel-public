// K-12 Done when, part 1: a Washington bill with three versions shows each diff on the bill page.
// The diffs are the ones the worker computes from HB 1128's recorded PDFs
// (services/ingest/tests/fixtures/wa_text/2025-26/1128/diffs.json, kept equal to the worker's
// output by services/ingest/tests/text/test_web_fixture.py). Core rows are written as the
// superuser, standing in for the normalizer.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

// The From and To menus use the page's router (CompareForm, K-207); the tests render outside one.
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: () => {}, push: () => {}, refresh: () => {} }) }));
import { billPage } from "@/lib/data/billPage";
import { addBills, createList } from "@/lib/data/lists";
import { VersionDiff, VersionList } from "@/components/VersionDiff";
import { VersionPath, stepLabel } from "@/components/VersionPath";
import { adjacentSteps, stepCounts } from "@/lib/data/versions";
import { admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

type Fixture = {
  versions: { key: string; label: string; page_count: number }[];
  diffs: { from: string; to: string; words_added: number; words_removed: number; hunks: unknown[] }[];
};

const fixture: Fixture = JSON.parse(
  readFileSync(
    fileURLToPath(
      new URL("../../../services/ingest/tests/fixtures/wa_text/2025-26/1128/diffs.json", import.meta.url),
    ),
    "utf8",
  ),
);

const t = tag();
const slug = `text-${t}`;
let core: Core;
let owner: { id: string };
const ids: Record<string, string> = {};

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Vera");
  await makeWorkspace(owner.id, slug, "Text test firm");
  await inWorkspace(owner.id, slug, async (tx) => {
    const list = await createList(tx, "Child care", null);
    await addBills(tx, list, core.jurisdictionId, "HB 1");
  });
  const c = await admin();
  try {
    const bill = core.bills[0]!.id;
    for (const [i, v] of fixture.versions.entries()) {
      const r = await c.query<{ id: string }>(
        `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url,
                                         version_date, text_sha256, text_object_key, page_count)
         values ($1, $2, $3, $4, $5, $6, '\\x00', $7, $8) returning id`,
        [bill, v.key, v.label, i + 2, `https://example.test/${v.key}.pdf`, `2026-0${i + 1}-15`, `text/${v.key}.txt`, v.page_count],
      );
      ids[v.key] = r.rows[0]!.id;
    }
    for (const d of fixture.diffs) {
      await c.query(
        `insert into core.bill_version_diffs (from_version_id, to_version_id, diff_version, words_added,
                                              words_removed, hunks)
         values ($1, $2, 'k12-v1', $3, $4, $5)`,
        [ids[d.from], ids[d.to], d.words_added, d.words_removed, JSON.stringify(d.hunks)],
      );
    }
    await c.query(
      `insert into core.summaries (version_id, compare_to_version_id, style, prompt_version, model, body) values
       ($1, null, 'plain', 'k12-v1', 'test-model', 'Creates a child care workforce standards board.'),
       ($2, $1, 'what_changed', 'k12-v1', 'test-model', 'Raises the board vote needed to act from five to six.')`,
      [ids["1128"], ids["1128-S"]],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  // core.summaries.compare_to_version_id does not cascade, so the notes go before the bill.
  const c = await admin();
  try {
    await c.query("delete from core.summaries where version_id = any($1::uuid[])", [Object.values(ids)]);
  } finally {
    await c.end();
  }
  await cleanup(t);
});

async function page(from?: string, to?: string) {
  const data = await inWorkspace(owner.id, slug, (tx) => billPage(tx, core.bills[0]!.id, { from, to }));
  expect(data).not.toBeNull();
  const d = data!;
  const html = renderToStaticMarkup(
    <VersionDiff href="/w/x/bills/y" versions={d.versions} pair={d.pair} diff={d.diff} summaries={d.summaries} />,
  );
  return { data: d, html };
}

describe("bill page version diff", () => {
  it("lists every version, with the summary where one exists", async () => {
    const { data } = await page();
    // The fixture bill's untexted "Original" plus the three versions of HB 1128.
    expect(data.versions.map((v) => v.label)).toEqual([
      "Original",
      "Original Bill",
      "Substitute Bill",
      "Second Substitute",
    ]);
    const html = renderToStaticMarkup(<VersionList versions={data.versions} summaries={data.summaries} />);
    expect(html).toContain("Creates a child care workforce standards board.");
    expect(html).toContain("Text not fetched yet.");
    expect(html).toContain("No summary yet.");
  });

  it("shows the latest step by default, with a link to the step before it", async () => {
    const { data, html } = await page();
    expect(data.pair!.map((v) => v.label)).toEqual(["Substitute Bill", "Second Substitute"]);
    // K-84: one line names the step, with Previous and Next step links instead of a tab per step.
    expect(html).toContain('Step 2 of 2<span class="diff-step-names">: Substitute Bill to Second Substitute</span>');
    expect(html).toContain(`?from=${ids["1128"]}&amp;to=${ids["1128-S"]}#diff">Previous step<span class="link-pending"`);
    expect(html).not.toMatch(/<a [^>]*>Next step/);
    expect(html).toContain("<ins>; and creating a new section</ins>");
    expect(html).toContain("from the bill text on the Legislature&#x27;s website");
    const first = await page(ids["1128"], ids["1128-S"]);
    expect(first.html).toContain('Step 1 of 2<span class="diff-step-names">: Original Bill to Substitute Bill</span>');
    expect(first.html).toContain(`?from=${ids["1128-S"]}&amp;to=${ids["1128-S2"]}#diff">Next step<span class="link-pending"`);
    expect(first.html).not.toMatch(/<a [^>]*>Previous step/);
  });

  it("numbers each change, links to it, and labels each side for the stacked phone view", async () => {
    const { data, html } = await page();
    const n = data.diff!.hunks.length;
    expect(n).toBeGreaterThan(1);
    for (let i = 1; i <= n; i++) {
      expect(html).toContain(`id="change-${i}" tabindex="-1"`);
      expect(html).toContain(`href="#change-${i}"`);
    }
    expect(html).toContain("Go to change");
    expect(html).toContain('data-label="Substitute Bill"');
    expect(html).toContain('data-label="Second Substitute"');
    // No sideways scroller around the diff, so its header can stick to the window.
    expect(html).not.toContain("scroll-x");
  });

  it("shows each of the three diffs, with page and line in both versions", async () => {
    const keys = fixture.versions.map((v) => v.key);
    const pairs: [string, string][] = [
      [keys[0]!, keys[1]!],
      [keys[1]!, keys[2]!],
      [keys[0]!, keys[2]!],
    ];
    for (const [a, b] of pairs) {
      const expected = fixture.diffs.find((d) => d.from === a && d.to === b)!;
      const { data, html } = await page(ids[a], ids[b]);
      expect(data.diff).not.toBeNull();
      expect(data.diff!.hunks).toHaveLength(expected.hunks.length);
      expect(html.match(/<article class="hunk" id="change-/g)!.length).toBe(expected.hunks.length);
      expect(html).toContain(
        `${expected.words_added.toLocaleString("en-US")} words added and ${expected.words_removed.toLocaleString("en-US")} words`,
      );
    }
    // Original to Substitute: the board vote rises from five to six members.
    const { html } = await page(ids["1128"], ids["1128-S"]);
    expect(html).toContain("<del>five</del>");
    expect(html).toContain("<ins>six</ins>");
    // K-194: each change's header names where it starts in both versions.
    expect(html).toContain("Original Bill (page 4, line 17) to Substitute Bill (page 4, line 24)");
    expect(html).toContain("Raises the board vote needed to act from five to six.");
  });

  it("puts the earlier version first whatever the order in the address", async () => {
    const { data, html } = await page(ids["1128-S2"], ids["1128"]);
    expect(data.pair!.map((v) => v.label)).toEqual(["Original Bill", "Second Substitute"]);
    // A pair that is not one step names itself and offers the latest step.
    expect(html).toContain('<span class="diff-step">Original Bill to Second Substitute</span>');
    expect(html).not.toContain("Step ");
    expect(html).toContain("Latest step");
  });

  it("says so when no version has text", async () => {
    const html = renderToStaticMarkup(
      <VersionDiff href="/w/x/bills/y" versions={[]} pair={null} diff={null} summaries={[]} />,
    );
    expect(html).toContain("No version text fetched yet");
    expect(html).toContain("From the bill text on the Legislature&#x27;s website.");
    expect(html).not.toContain("last read time not recorded");
  });

  it("names its source when only one version has text", async () => {
    const one = {
      id: "v1",
      label: "Original Bill",
      note: null,
      versionDate: "2025-01-13",
      url: "https://example.test/1128.pdf",
      pageCount: 12,
      hasText: true,
      fromScan: false,
    };
    const html = renderToStaticMarkup(
      <VersionDiff href="/w/x/bills/y" versions={[one]} pair={null} diff={null} summaries={[]} />,
    );
    expect(html).toContain("Only one version has text so far");
    expect(html).toContain("From the bill text on the Legislature&#x27;s website.");
    expect(html).not.toContain("last read time not recorded");
  });
});

describe("bill text page list of versions (K-84)", () => {
  async function steps() {
    const c = await admin();
    try {
      return await stepCounts({ client: c }, core.bills[0]!.id);
    } finally {
      await c.end();
    }
  }

  it("reads the word counts of each stored diff of the bill", async () => {
    const counts = await steps();
    for (const d of fixture.diffs) {
      const s = counts.find((x) => x.fromId === ids[d.from] && x.toId === ids[d.to]);
      expect(s).toMatchObject({ wordsAdded: d.words_added, wordsRemoved: d.words_removed });
    }
  });

  it("lists each version with text in order, with each step's word counts between them", async () => {
    const { data } = await page();
    const counts = await steps();
    const html = renderToStaticMarkup(
      <VersionPath
        href="/bills/wa/2025-26/x/text"
        versions={data.versions}
        shown={data.versions[data.versions.length - 1]!}
        pair={data.pair}
        steps={counts}
        keep={{ version: null, from: null, to: null }}
      />,
    );
    const kinds = [...html.matchAll(/<li class="vp-(version|step)"/g)].map((m) => m[1]);
    // Three versions with text (the untexted "Original" is left out) and the two steps between them.
    expect(kinds).toEqual(["version", "step", "version", "step", "version"]);
    const order = ["Original Bill", "Substitute Bill", "Second Substitute"].map((l) => html.indexOf(`>${l}</a>`));
    expect(order.every((x, i) => x > 0 && (i === 0 || x > order[i - 1]!))).toBe(true);
    for (const [a, b] of adjacentSteps(data.versions)) {
      const d = fixture.diffs.find((x) => ids[x.from] === a.id && ids[x.to] === b.id)!;
      expect(html).toContain(`?from=${a.id}&amp;to=${b.id}#diff`);
      expect(html).toContain(
        stepLabel({ fromId: a.id, toId: b.id, wordsAdded: d.words_added, wordsRemoved: d.words_removed }),
      );
    }
    // The pair that skips a version is stored too, but never offered (decision 0056).
    expect(html).not.toContain(`?from=${ids["1128"]}&amp;to=${ids["1128-S2"]}`);
    // The version shown and the step compared are marked by the attribute the rail styles.
    expect(html).toMatch(/<li class="vp-version" aria-current="true"><a href="[^"]*#text">Second Substitute</);
    expect(html.match(/<li class="vp-step" aria-current="true">/g)).toHaveLength(1);
    expect(html.indexOf('<li class="vp-step" aria-current="true">')).toBeGreaterThan(html.indexOf(">Substitute Bill</a>"));
  });

  it("says when a step is not compared yet, and does not link it", () => {
    const v = (id: string, label: string) => ({
      id,
      label,
      note: null,
      versionDate: "2025-01-13",
      url: `https://example.test/${id}.pdf`,
      pageCount: 1,
      hasText: true,
      fromScan: false,
    });
    const versions = [v("a", "Original Bill"), v("b", "Substitute Bill")];
    const html = renderToStaticMarkup(
      <VersionPath
        href="/t"
        versions={versions}
        shown={versions[1]!}
        pair={[versions[0]!, versions[1]!]}
        steps={[]}
        keep={{ version: null, from: null, to: null }}
      />,
    );
    expect(html).toContain("<span>Not compared yet</span>");
    expect(html).not.toContain("#diff");
    expect(html).toContain("Jan 13, 2025");
    expect(stepLabel({ fromId: "a", toId: "b", wordsAdded: 0, wordsRemoved: 0 })).toBe("Same wording");
    expect(stepLabel({ fromId: "a", toId: "b", wordsAdded: 1, wordsRemoved: 1200 })).toBe(
      "1 word added, 1,200 removed",
    );
  });
});
