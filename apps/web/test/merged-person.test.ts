// Decision 0107: the repair keeps a duplicate profile that a workspace follows, with no roles and
// merged_into set to the survivor. Its page sends the link on to the survivor instead of a 404.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { personSurvivor } from "@/lib/data/people";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let web: Client;
const people: string[] = [];
let survivor = "";
let merged = "";
let seated = "";
let plain = "";

beforeAll(async () => {
  core = await makeCore(t);
  web = await webClient();
  const c = await admin();
  try {
    const person = async (name: string, mergedInto: string | null) => {
      const r = await c.query<{ id: string }>(
        "insert into core.people (full_name, sort_name, merged_into) values ($1, $1, $2) returning id",
        [`${name} ${t}`, mergedInto],
      );
      people.push(r.rows[0]!.id);
      return r.rows[0]!.id;
    };
    const seat = (id: string, start: string) =>
      c.query("insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, 'Democratic', $3)", [
        id,
        core.lower,
        start,
      ]);
    survivor = await person("Survivor", null);
    await seat(survivor, "2027-01-11");
    merged = await person("Merged", survivor);
    // Merged but still seated: its own page shows, so it is not sent on.
    seated = await person("Seated", survivor);
    await seat(seated, "2025-01-13");
    plain = await person("Plain", null);
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.person_roles where person_id = any($1::uuid[])", [people]);
    await c.query("update core.people set merged_into = null where id = any($1::uuid[])", [people]);
    await c.query("delete from core.people where id = any($1::uuid[])", [people]);
  } finally {
    await c.end();
  }
  await web?.end();
  await cleanup(t);
});

describe("a merged profile's page (decision 0107)", () => {
  it("names the survivor only for a merged profile with no roles", async () => {
    expect(await personSurvivor(web, merged)).toBe(survivor);
    expect(await personSurvivor(web, seated)).toBeNull();
    expect(await personSurvivor(web, plain)).toBeNull();
    expect(await personSurvivor(web, survivor)).toBeNull();
    expect(await personSurvivor(web, "0190f0aa-0000-7000-8000-00000000dead")).toBeNull();
  });

  it("redirects the page to the survivor before it gives up", () => {
    const page = readFileSync(join(__dirname, "..", "app/(public)/people/[id]/page.tsx"), "utf8");
    const missing = page.slice(page.indexOf("if (!data) {"));
    expect(missing).toContain("const survivor = await loadPersonSurvivor(id);");
    expect(missing.indexOf("permanentRedirect(`/people/${survivor}`)")).toBeLessThan(missing.indexOf("notFound()"));
  });

  it("shows the survivor in the side panel too, so a merged follow does not open an empty panel", () => {
    const panel = readFileSync(join(__dirname, "..", "lib/actions/panel.tsx"), "utf8");
    expect(panel).toContain("const survivor = await loadPersonSurvivor(a);");
    expect(panel).toContain("personPanel(survivor, kept)");
  });
});
