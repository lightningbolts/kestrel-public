// K-1040 (decision 0910): a plain search for "housing" must not also find "house" through the
// English stemmer, while "house", quoted searches, `or`, and bill-number matches keep working.
// The count agrees with the rows, marks never bold HOUSE for "housing", and a search with no
// listed word keeps the SQL it sent before.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { billListWhere, countBills, listBillsInOrder, MARK_START, searchMarks } from "@/lib/data/public";
import { collides, STEM_COLLISIONS } from "@/lib/data/stemCollision";
import { markedRuns } from "@/components/SearchMatch";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const t = tag();
let c: Client;
let core: Core;

async function bill(
  n: number,
  f: { identifier?: string; billType?: string; title: string; description?: string; subjects?: string[]; on?: string },
): Promise<string> {
  const s = await c.query<{ session_id: string; origin_chamber_id: string }>(
    "select session_id, origin_chamber_id from core.bills where id = $1",
    [core.bills[0]!.id],
  );
  const r = await c.query<{ id: string }>(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                             title, description, subjects, stage, last_action_on, content_hash, changed_at)
     values ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'in_committee', $10, '\\x00', now()) returning id`,
    [
      core.jurisdictionId,
      s.rows[0]!.session_id,
      s.rows[0]!.origin_chamber_id,
      f.billType ?? "HB",
      n,
      f.identifier ?? `HB ${n}`,
      f.title,
      f.description ?? null,
      f.subjects ?? [],
      f.on ?? "2027-02-01",
    ],
  );
  return r.rows[0]!.id;
}

const ids: Record<string, string> = {};

beforeAll(async () => {
  c = await admin();
  core = await makeCore(t);
  // A listed legislature is one of the kinds the list queries read (makeCore's kind is 'city').
  await c.query("update core.jurisdictions set kind = 'territory' where id = $1", [core.jurisdictionId]);
  ids.house = await bill(501, {
    title: "Speaker of the House",
    subjects: ["SPEAKER OF THE HOUSE"],
  });
  ids.housing = await bill(502, { title: "Housing assistance program" });
  ids.possessive = await bill(503, { title: "Tenant protections for housing's residents" });
  ids.housingTax = await bill(504, { title: "Housing and tax credits" });
  ids.houseTax = await bill(505, {
    title: "Speaker of the House tax policy",
    subjects: ["SPEAKER OF THE HOUSE", "Taxation"],
  });
  ids.mixed = await bill(506, {
    title: "The House and housing policy",
    description: "A bill about the House and a housing program.",
    subjects: ["SPEAKER OF THE HOUSE", "Housing assistance"],
  });
  // Found by its number "housing HB 1616" even though its title and subject only say House.
  ids.number = await bill(1616, {
    billType: "HOUSINGHB",
    identifier: "HB 1616",
    title: "Speaker of the House",
    subjects: ["SPEAKER OF THE HOUSE"],
  });
}, 60_000);

afterAll(async () => {
  await c.end();
  await cleanup(t);
});

describe("housing does not match only house", () => {
  it("applies whenever the query says housing and not house, houses or housed", () => {
    expect([...STEM_COLLISIONS]).toEqual(["housing"]);
    expect(collides("housing")).toBe(true);
    expect(collides("Housing tax")).toBe(true);
    expect(collides('"affordable housing"')).toBe(true);
    expect(collides("housing or rent")).toBe(true);
    expect(collides("housing -tax")).toBe(true);
    expect(collides("housing's")).toBe(true);
    expect(collides("low-income housing")).toBe(true);
    expect(collides("house")).toBe(false);
    expect(collides("houses")).toBe(false);
    expect(collides("housed")).toBe(false);
    expect(collides("house or housing")).toBe(false);
    expect(collides("housing houses")).toBe(false);
    expect(collides("housing housed")).toBe(false);
    expect(collides("unhoused")).toBe(false);
    expect(collides("warehouse")).toBe(false);
  });

  it("skips a bill that only says house, keeps Housing and housing's, and agrees with the count", async () => {
    const filters = { abbrs: [core.abbr], q: "housing" };
    const rows = (await listBillsInOrder(c, { ...filters, limit: 100 })).rows;
    const found = new Set(rows.map((r) => r.id));
    expect(found.has(ids.house!)).toBe(false);
    expect(found.has(ids.housing!)).toBe(true);
    expect(found.has(ids.possessive!)).toBe(true);
    expect(found.has(ids.mixed!)).toBe(true);
    expect(rows.length).toBe(await countBills(c, filters));
  });

  it("works with a second word: housing tax skips house tax and keeps housing tax", async () => {
    const filters = { abbrs: [core.abbr], q: "housing tax" };
    const rows = (await listBillsInOrder(c, { ...filters, limit: 100 })).rows;
    const found = new Set(rows.map((r) => r.id));
    expect(found.has(ids.houseTax!)).toBe(false);
    expect(found.has(ids.housingTax!)).toBe(true);
    expect(rows.length).toBe(await countBills(c, filters));
  });

  it("applies to quoted searches, and leaves house and house-or-housing searches as they were", async () => {
    const house = await listBillsInOrder(c, { abbrs: [core.abbr], q: "house", limit: 100 });
    expect(house.rows.map((r) => r.id)).toContain(ids.house);
    const quoted = await listBillsInOrder(c, { abbrs: [core.abbr], q: '"housing"', limit: 100 });
    expect(quoted.rows.map((r) => r.id)).not.toContain(ids.house);
    expect(quoted.rows.map((r) => r.id)).toContain(ids.housing);
    const or = await listBillsInOrder(c, { abbrs: [core.abbr], q: "housing or house", limit: 100 });
    expect(or.rows.map((r) => r.id)).toEqual(expect.arrayContaining([ids.house, ids.housing]));
  });

  it("still matches a Speaker of the House bill found by its number", async () => {
    const rows = (await listBillsInOrder(c, { abbrs: [core.abbr], q: "housing HB 1616", limit: 100 })).rows;
    expect(rows.map((r) => r.id)).toContain(ids.number);
  });

  it("does not bold HOUSE for housing, and does not pick a House-only subject or description", async () => {
    const marks = await searchMarks(c, [ids.mixed!, ids.house!], "housing");
    const mixed = marks.get(ids.mixed!)!;
    expect(mixed.title).not.toBeNull();
    expect(markedRuns(mixed.title!).filter((r) => r.hit).map((r) => r.text.toLowerCase())).toEqual(["housing"]);
    const subjects = await searchMarks(c, [ids.house!], "housing");
    expect(subjects.get(ids.house!)!.title).toBeNull();
    expect(subjects.get(ids.house!)!.snippet).toBeNull();
    const mixedMarks = await searchMarks(c, [ids.mixed!], "housing");
    // The shown title matched, so no line picks a subject.
    expect(mixedMarks.get(ids.mixed!)!.snippet).toBeNull();
    const description = await bill(507, {
      title: "Housing program",
      description: "The Speaker of the House and a housing program.",
      subjects: ["SPEAKER OF THE HOUSE"],
    });
    const noTitle = await bill(508, {
      title: "A generic bill",
      description: "The Speaker of the House and a housing program.",
      subjects: ["SPEAKER OF THE HOUSE"],
    });
    const more = await searchMarks(c, [description, noTitle], "housing");
    expect(markedRuns(more.get(description!)!.title!).filter((r) => r.hit).map((r) => r.text)).toEqual(["Housing"]);
    const snip = more.get(noTitle!)!.snippet!;
    expect(snip.field).toBe("description");
    expect(markedRuns(snip.text).filter((r) => r.hit).map((r) => r.text.toLowerCase())).toEqual(["housing"]);
    expect(snip.text).not.toContain(MARK_START + "House");
    expect(snip.text).not.toContain(MARK_START + "HOUSE");
    const subjectBill = await bill(509, {
      title: "A generic bill",
      subjects: ["SPEAKER OF THE HOUSE", "Housing assistance"],
    });
    const sub = (await searchMarks(c, [subjectBill], "housing")).get(subjectBill)!;
    expect(sub.title).toBeNull();
    expect(sub.snippet?.field).toBe("subjects");
    expect(sub.snippet!.text).not.toContain("HOUSE");
    expect(markedRuns(sub.snippet!.text).filter((r) => r.hit).map((r) => r.text)).toEqual(["Housing"]);
  });

  it("marks housing's and low-income housing without bolding HOUSE", async () => {
    const poss = (await searchMarks(c, [ids.possessive!], "housing's")).get(ids.possessive!)!;
    expect(poss.title).not.toBeNull();
    const possHits = markedRuns(poss.title!).filter((r) => r.hit).map((r) => r.text.toLowerCase());
    expect(possHits.join(" ")).toContain("housing");
    expect(possHits.join(" ")).not.toContain("house ");
    expect(poss.title).not.toContain("\uE002");
    const low = await bill(510, { title: "Low-income housing tax credit" });
    const lowMarks = (await searchMarks(c, [low], "low-income housing")).get(low)!;
    expect(lowMarks.title).not.toBeNull();
    const lowHits = markedRuns(lowMarks.title!).filter((r) => r.hit).map((r) => r.text.toLowerCase());
    expect(lowHits.join(" ")).toContain("housing");
    const house = (await searchMarks(c, [ids.house!], "housing's")).get(ids.house!)!;
    expect(house.title).toBeNull();
    expect(house.snippet).toBeNull();
  });

  it("uses the listed-word check only for a listed word, and keeps the old SQL otherwise", () => {
    const params: unknown[] = [];
    const where = billListWhere({ q: "house" }, params);
    expect(where).toEqual([
      "b.removed_at is null",
      "(b.search @@ websearch_to_tsquery('english', $1) or upper(replace(b.identifier, ' ', '')) = upper(replace($1, ' ', '')))",
    ]);
    expect(params).toEqual(["house"]);

    const hp: unknown[] = [];
    const hw = billListWhere({ q: "housing" }, hp).join(" and ");
    // The check stays inside a case, never as a plain regex condition, so Postgres walks the
    // list's index instead of reading every stem match (decision 0910).
    expect(hw).toContain(
      "(case when concat_ws(' ', b.title, b.description, core.subjects_text(b.subjects)) ~* '\\mhouse[sd]?\\M'",
    );
    expect(hw).toContain(
      "then to_tsvector('english', regexp_replace(concat_ws(' ', b.identifier, b.title, b.description, core.subjects_text(b.subjects)), '\\mhouse[sd]?\\M', 'xhousex', 'gi')) @@ websearch_to_tsquery('english', $1)",
    );
    expect(hw).toContain("else true end)");
    expect(hw).not.toContain("core.subjects_text(b.subjects) ~*");
    expect(hp).toEqual(["housing"]);
    expect(hw).toContain("b.search @@ websearch_to_tsquery('english', $1)");
  });

  it("sends the same searchMarks SQL and parameters for house as before", async () => {
    const seen: { text: string; values: unknown[] }[] = [];
    const recorded = new Proxy(c, {
      get(target, prop, receiver) {
        if (prop !== "query") return Reflect.get(target, prop, receiver);
        return (text: string, values?: unknown[]) => {
          seen.push({ text, values: values ?? [] });
          return target.query(text, values);
        };
      },
    });
    await searchMarks(recorded, [ids.house!], "house");
    expect(seen).toHaveLength(1);
    expect(seen[0]!.text).not.toContain("to_tsquery('simple'");
    expect(seen[0]!.text).not.toContain("~*");
    expect(seen[0]!.values).toHaveLength(6);
    expect(seen[0]!.values[1]).toBe("house");
  });
});
