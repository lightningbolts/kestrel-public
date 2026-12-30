// K-53: the bill page and the text page show the stored plain-English summaries (decision 0064).
// Core rows are written as the superuser, standing in for the normalizer and the text worker.
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { BillText } from "@/components/BillText";
import { PlainSummaryBox, newestPlainSummary, plainSummaries } from "@/components/PlainSummary";
import { billSummaries, billVersions, type Version } from "@/lib/data/versions";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
const ids: Record<string, string> = {};

const PLAIN_ORIGINAL = "Requires landlords to serve eviction notices by certified mail.";
const PLAIN_SUB = "Requires certified mail for eviction notices and delays the start to July 1.";

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  const bill = core.bills[0]!.id;
  for (const [i, label] of ["Original Bill", "Substitute", "Second Substitute"].entries()) {
    const r = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, version_date,
                                       text_sha256, text_object_key, page_count)
       values ($1, $2, $3, $4, $5, $6, '\\x00', $7, 2) returning id`,
      [bill, `s-${t}-${i}`, label, 10 + i, `https://example.test/${i}.pdf`, `2026-0${i + 1}-15`, `text/${t}-s${i}.txt`],
    );
    ids[label] = r.rows[0]!.id;
  }
  // The newest version has only a "what changed" note, so the newest plain summary is the
  // substitute's. An older prompt version of the substitute's summary must lose to the newer one.
  await c.query(
    `insert into core.summaries (version_id, compare_to_version_id, style, prompt_version, model, body, created_at)
     values ($1, null, 'plain', 'k12-v1', 'gemini-test', $2, '2026-02-01T18:00:00Z'),
            ($3, null, 'plain', 'k12-v0', 'gemini-test', 'An older summary.', '2026-02-01T17:00:00Z'),
            ($3, null, 'plain', 'k12-v1', 'gemini-test', $4, '2026-02-20T18:30:00Z'),
            ($5, $3, 'what_changed', 'k12-v1', 'gemini-test', 'Moves the start date.', '2026-03-20T18:30:00Z')`,
    [ids["Original Bill"], PLAIN_ORIGINAL, ids["Substitute"], PLAIN_SUB, ids["Second Substitute"]],
  );
});

afterAll(async () => {
  // compare_to_version_id has no cascade, so the notes go before the versions.
  await c.query("delete from core.summaries where version_id = any($1)", [Object.values(ids)]);
  await c.end();
  await cleanup(t);
});

const reader = () => ({ client: c });

describe("public plain-English summaries", () => {
  it("picks the newest version that has a plain summary", async () => {
    const bill = core.bills[0]!.id;
    const picked = newestPlainSummary(await billVersions(reader(), bill), await billSummaries(reader(), bill));
    expect(picked!.version.label).toBe("Substitute");
    expect(picked!.summary.body).toBe(PLAIN_SUB);
  });

  it("renders the summary with its version, machine-written label, as-of time, and source", async () => {
    const bill = core.bills[0]!.id;
    const picked = newestPlainSummary(await billVersions(reader(), bill), await billSummaries(reader(), bill))!;
    const html = renderToStaticMarkup(
      <PlainSummaryBox version={picked.version} summary={picked.summary} timeZone="America/Los_Angeles" />,
    );
    expect(html).toContain(PLAIN_SUB);
    expect(html).toContain("<strong>Machine-written</strong> from Substitute, Feb 15, 2026.");
    expect(html).toContain("Generated with gemini-test.");
    expect(html).toContain("As of Feb 20, 2026");
    expect(html).toContain("from Kestrel&#x27;s summary job");
  });

  it("has no summary when no version has a plain one", async () => {
    const bill = core.bills[0]!.id;
    const versions = await billVersions(reader(), bill);
    const notes = (await billSummaries(reader(), bill)).filter((s) => s.style !== "plain");
    expect(newestPlainSummary(versions, notes)).toBeNull();
    expect(newestPlainSummary(versions, [])).toBeNull();
    // Another bill with no stored summaries at all.
    const other = core.bills[1]!.id;
    expect(newestPlainSummary(await billVersions(reader(), other), await billSummaries(reader(), other))).toBeNull();
  });

  it("shows each version's own summary above its text, and no box for a version without one", async () => {
    const bill = core.bills[0]!.id;
    const versions = await billVersions(reader(), bill);
    const plain = plainSummaries(await billSummaries(reader(), bill));
    const show = (label: string) => {
      const v = versions.find((x) => x.label === label) as Version;
      return renderToStaticMarkup(
        <BillText versions={versions} version={v} text={null} summary={plain.get(v.id) ?? null} />,
      );
    };
    expect(show("Original Bill")).toContain(PLAIN_ORIGINAL);
    expect(show("Substitute")).toContain(PLAIN_SUB);
    const newest = show("Second Substitute");
    expect(newest).not.toContain("Machine-written");
    expect(newest).not.toContain("Moves the start date.");
  });
});

// The bill page itself, with the reader's cookie and session stubbed out (no district, signed
// out). The test legislature is not a state, so its address does not resolve: the stub reads the
// bill by id through the same public reader the page uses.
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

describe("public bill page summary box", () => {
  const page = async (billId: string) => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    return renderToStaticMarkup(
      await BillPage({
        params: Promise.resolve({ state: "wa", session: "2027-28", id: billId }),
        searchParams: Promise.resolve({}),
      }),
    );
  };

  it("shows the newest plain summary under What it does, labelled machine-written", async () => {
    const html = await page(core.bills[0]!.id);
    expect(html).toContain("Plain-English summary");
    expect(html).toContain(PLAIN_SUB);
    expect(html).toContain("<strong>Machine-written</strong> from Substitute");
    expect(html.indexOf("What it does")).toBeLessThan(html.indexOf("Plain-English summary"));
    expect(html.indexOf("Plain-English summary")).toBeLessThan(html.indexOf("Where it stands"));
  });

  it("leaves the box out when the bill has no summary", async () => {
    const html = await page(core.bills[1]!.id);
    expect(html).toContain("What it does");
    expect(html).not.toContain("Plain-English summary");
    expect(html).not.toContain("Machine-written");
  });
});
