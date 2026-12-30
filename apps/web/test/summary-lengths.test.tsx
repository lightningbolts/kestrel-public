// K-61: the bill page's summary lengths (decision 0072). Core rows are written as the superuser,
// standing in for the normalizer and the text worker.
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { LENGTHS, pickLength, summaryChoices } from "@/components/SummaryLengths";
import { legalDetail, summaryLengths } from "@/lib/data/machineText";
import { billSummaries, billVersions } from "@/lib/data/versions";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
const ids: Record<string, string> = {};

const PLAIN = "Requires landlords to serve eviction notices by certified mail, starting July 1.";
const SENTENCE = "Makes landlords send eviction notices by certified mail.";
const WORDS = "This substitute requires landlords to serve eviction notices by certified mail.";
const LEGAL = {
  sections: [{ section: "Sec. 1", effect: "Requires certified mail for notices." }],
  statutes: [{ cite: "RCW 59.12.040", action: "amends" }],
  definitions: [{ term: "Certified mail", meaning: "Mail with a signed receipt." }],
  effective_dates: ["July 1, 2027: the notice rule."],
  penalties: [],
};
const OLD_SENTENCE = "An older version's one sentence.";

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  const [first, second, third] = core.bills.map((b) => b.id);
  const version = async (bill: string, key: string, label: string, ordinal: number) => {
    const r = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, version_date,
                                       text_sha256, text_object_key, page_count)
       values ($1, $2, $3, $4, $5, '2027-02-15', '\\x00', $6, 2) returning id`,
      [bill, `l-${t}-${key}`, label, ordinal, `https://example.test/${key}.pdf`, `text/${t}-l${key}.txt`],
    );
    ids[key] = r.rows[0]!.id;
  };
  await version(first!, "orig", "Original Bill", 20);
  await version(first!, "sub", "Substitute", 21);
  await version(second!, "plain-only", "Original Bill", 20);
  await version(third!, "sentence-only", "Original Bill", 20);
  await c.query(
    `insert into core.summaries (version_id, style, prompt_version, model, body, created_at)
     values ($1, 'plain', 'k12-v1', 'gemini-test', $2, '2027-02-20T18:30:00Z'),
            ($3, 'plain', 'k12-v1', 'gemini-test', 'Only the plain summary.', '2027-02-20T18:30:00Z')`,
    [ids.sub, PLAIN, ids["plain-only"]],
  );
  await c.query(
    `insert into core.summary_lengths (version_id, prompt_version, model, one_sentence, hundred_words, legal,
                                       input_chars, text_chars, created_at)
     values ($1, 'k61-v1', 'gemini-test', $2, null, null, 10, 10, '2027-02-10T18:00:00Z'),
            ($3, 'k61-v0', 'gemini-test', 'An older prompt.', null, null, 10, 10, '2027-02-20T17:00:00Z'),
            ($3, 'k61-v1', 'gemini-test', $4, $5, $6, 10, 20, '2027-02-21T18:00:00Z'),
            ($7, 'k61-v1', 'gemini-test', 'Just one sentence.', null, null, 10, 10, '2027-02-21T18:00:00Z')`,
    [ids.orig, OLD_SENTENCE, ids.sub, SENTENCE, WORDS, JSON.stringify(LEGAL), ids["sentence-only"]],
  );
});

afterAll(async () => {
  await c.query("delete from core.summaries where version_id = any($1)", [Object.values(ids)]);
  await c.end();
  await cleanup(t);
});

const reader = () => ({ client: c });
const choicesFor = async (bill: string) =>
  summaryChoices(await billVersions(reader(), bill), await billSummaries(reader(), bill), await summaryLengths(reader(), bill));

describe("summary lengths", () => {
  it("offers every stored length of the newest version, in order", async () => {
    const picked = (await choicesFor(core.bills[0]!.id))!;
    expect(picked.version.label).toBe("Substitute");
    expect(picked.choices.map((ch) => ch.value)).toEqual(LENGTHS.map((l) => l.value));
    const [sentence, plain, words, legal] = picked.choices;
    expect(sentence).toMatchObject({ kind: "text", body: SENTENCE, adapter: "bill-summary-lengths", partial: true });
    expect(plain).toMatchObject({ kind: "text", body: PLAIN, adapter: "bill-summary", partial: false });
    expect(words).toMatchObject({ kind: "text", body: WORDS });
    expect(legal!.kind === "legal" && legal!.legal.statutes).toEqual([{ cite: "RCW 59.12.040", action: "amends" }]);
    // Never the older version's or the older prompt's text.
    expect(JSON.stringify(picked)).not.toContain(OLD_SENTENCE);
    expect(JSON.stringify(picked)).not.toContain("An older prompt.");
  });

  it("offers only what exists, and nothing when no length is stored", async () => {
    expect((await choicesFor(core.bills[1]!.id))!.choices.map((ch) => ch.value)).toEqual(["plain"]);
    expect((await choicesFor(core.bills[2]!.id))!.choices.map((ch) => ch.value)).toEqual(["sentence"]);
    expect(summaryChoices([], [], [])).toBeNull();
  });

  it("picks the asked length when it exists, else the plain summary, else the first", async () => {
    const all = (await choicesFor(core.bills[0]!.id))!.choices;
    expect(pickLength(all, "legal")).toBe("legal");
    expect(pickLength(all, "made-up")).toBe("plain");
    expect(pickLength(all, null)).toBe("plain");
    expect(pickLength((await choicesFor(core.bills[2]!.id))!.choices, "plain")).toBe("sentence");
  });

  it("reads the legal detail defensively", () => {
    expect(legalDetail({ sections: [], statutes: [] })).toBeNull();
    expect(legalDetail([])).toBeNull();
    expect(legalDetail({ penalties: ["A fine.", 3, ""], sections: [{ section: "Sec. 1" }] })).toEqual({
      sections: [],
      statutes: [],
      definitions: [],
      effectiveDates: [],
      penalties: ["A fine."],
    });
  });
});

vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/pageLoads", async (orig) => {
  const real = await orig<typeof import("@/lib/data/pageLoads")>();
  const { publicBill, withPublic } = await import("@/lib/data/public");
  return {
    ...real,
    loadBill: async (_state: string, _session: string, id: string) => {
      const page = await withPublic((client) => publicBill(client, id));
      return page ? { ...page, currentSessionIdentifier: null } : null;
    },
  };
});

describe("bill page summary lengths", () => {
  const page = async (billId: string, query: Record<string, string> = {}) => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    return renderToStaticMarkup(
      await BillPage({
        params: Promise.resolve({ state: "wa", session: "2027-28", id: billId }),
        searchParams: Promise.resolve(query),
      }),
    );
  };

  it("shows a segment per length and, by default (as without scripts), the plain summary", async () => {
    const html = await page(core.bills[0]!.id);
    expect(html).toContain('aria-label="Summary length"');
    for (const l of LENGTHS) expect(html).toContain(`?summary=${l.value}#summary`);
    expect(html).toMatch(/aria-current="page"[^>]*>Plain English</);
    expect(html).toContain(PLAIN);
    expect(html).not.toContain(SENTENCE);
    expect(html).toContain("<strong>Machine-written</strong> from Substitute");
    expect(html).toContain("Generated with gemini-test.");
  });

  it("shows each length with its label when the address asks for it", async () => {
    const sentence = await page(core.bills[0]!.id, { summary: "sentence" });
    expect(sentence).toContain(SENTENCE);
    expect(sentence).toMatch(/Covers only the first \d+% of this version&#x27;s text; later sections are not summarized\./);
    expect(sentence).toContain("Kestrel&#x27;s summary lengths job");
    const legal = await page(core.bills[0]!.id, { summary: "legal" });
    for (const s of ["Sections", "Statutes", "RCW 59.12.040", "Definitions", "Effective dates", "Machine-written</strong> from Substitute"])
      expect(legal).toContain(s);
    expect(legal).not.toContain("<h3>Penalties</h3>");
    expect(await page(core.bills[0]!.id, { summary: "words" })).toContain(WORDS);
  });

  it("draws no control for a single length, and no box with none", async () => {
    const single = await page(core.bills[2]!.id, { summary: "plain" });
    expect(single).toContain("Just one sentence.");
    expect(single).not.toContain('aria-label="Summary length"');
  });
});

// The live `summary` parameter wins over the server's first choice (after Back from the text page,
// the restored address keeps its length), and a parameter this version lacks falls back.
describe("length switch and the address", () => {
  const options = ["plain", "legal"].map((v) => ({ value: v, label: v, href: `/b?summary=${v}#summary` }));
  const panels = { plain: <p>Plain panel</p>, legal: <p>Legal panel</p> };
  const render = async (search: string) => {
    vi.resetModules();
    vi.doMock("next/navigation", async (orig) => ({
      ...(await orig<object>()),
      useSearchParams: () => new URLSearchParams(search),
    }));
    const { LengthSwitch } = await import("@/components/LengthSwitch");
    const html = renderToStaticMarkup(<LengthSwitch options={options} initial="plain" panels={panels} />);
    vi.doUnmock("next/navigation");
    return html;
  };

  it("shows the length the address names", async () => {
    const html = await render("summary=legal");
    expect(html).toContain("Legal panel");
    expect(html).not.toContain("Plain panel");
    expect(html).toMatch(/aria-current="page"[^>]*>legal</);
  });

  it("falls back to the initial length for an unknown or missing parameter", async () => {
    for (const search of ["summary=words", "summary=constructor", ""]) {
      const html = await render(search);
      expect(html).toContain("Plain panel");
      expect(html).not.toContain("Legal panel");
    }
  });
});
