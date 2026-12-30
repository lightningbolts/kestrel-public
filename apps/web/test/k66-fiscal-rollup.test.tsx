// The fiscal roll-up (K-66, docs/decisions/0248) reads only precomputed lines: the insights job's
// `fiscal` panel and core.fiscal_rollups, written here as the superuser, standing in for the
// workers. Checks: each scope's lines, a guest reads only their client's list lines, every figure
// links to its notes, the notes resolve to OFM pages, and "Not parsed" is its own line, never $0.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { addClient } from "@/lib/data/members";
import { addBills, createList } from "@/lib/data/lists";
import { notesBehind, notesHref, rollup, rollupTable, scopeChoices, type RollupLine } from "@/lib/data/fiscalRollup";
import { clients } from "@/lib/data/members";
import { FiscalRollupTables, FiscalSummary } from "@/components/FiscalRollup";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k66f-${t}`;
let core: Core;
let owner: { id: string };
let guest: { id: string };
let wsId: string;
let c1: string;
let c2: string;
let listId: string;
let sessionId: string;
// Package ids are global; keep this run's apart from any other.
const PKG = 900_000_000 + Math.floor(Math.random() * 90_000_000);
const COUNTED = "2027-02-20T18:40:00+00:00";

function line(l: Partial<RollupLine> & Pick<RollupLine, "line">): RollupLine {
  return { biennium: "", label: "", amount: null, notes: [], bill_ids: [], ...l };
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Odette");
  guest = await makeUser(t, "Gwen");
  wsId = await makeWorkspace(owner.id, slug, "Fiscal firm");
  await inWorkspace(owner.id, slug, async (tx) => {
    c1 = await addClient(tx, "Tenants Union");
    c2 = await addClient(tx, "Water District");
    listId = await createList(tx, "Tenants bills", c1);
    await addBills(tx, listId, core.jurisdictionId, "HB 1, HB 2");
  });
  await addMember(guest.id, wsId, "guest", c1);
  const [b1, b2, b3] = core.bills.map((b) => b.id) as [string, string, string];
  const url = (p: number) => `https://fnspublic.ofm.wa.gov/FNSPublicSearch/GetPDF?packageID=${p}`;
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'team' where id = $1", [wsId]);
    sessionId = (await c.query<{ id: string }>("select session_id as id from core.bills where id = $1", [b1])).rows[0]!.id;
    await c.query(
      `insert into core.fiscal_note_packages (package_id, bill_id, version_key, proposed, status, title, published_on,
                                              source_url, content_hash, changed_at, parse_status)
       values ($1, $3, '1', false, 'final', 't', '2027-02-01', $4, '\\x00', now(), 'parsed'),
              ($2, $5, '2', false, 'final', 't', '2027-02-02', $6, '\\x00', now(), 'needs_review')`,
      [PKG, PKG + 1, b1, url(PKG), b2, url(PKG + 1)],
    );
    await c.query(
      `insert into core.fiscal_notes (bill_id, agency, published_on, amounts, source_url, parse_status, package_id, page, impact)
       values ($1, 'Department of Commerce', '2027-02-01', '{"2027-29": {"General Fund-State 001-1": 251141}}', $2, 'parsed', $3, 3, 'estimated'),
              ($4, 'Local Government', '2027-02-02', '{}', $5, 'needs_review', $6, 7, 'estimated')`,
      [b1, `${url(PKG)}#page=3`, PKG, b2, `${url(PKG + 1)}#page=7`, PKG + 1],
    );
    const lines: RollupLine[] = [
      line({ line: "total", biennium: "2027-29", amount: 251141, notes: [`${PKG}:3`], bill_ids: [b1] }),
      line({ line: "fund", biennium: "2027-29", label: "General Fund-State 001-1", amount: 251141, notes: [`${PKG}:3`], bill_ids: [b1] }),
      line({ line: "agency", biennium: "2027-29", label: "Department of Commerce", amount: 251141, notes: [`${PKG}:3`], bill_ids: [b1] }),
      line({ line: "not_parsed", notes: [`${PKG + 1}:7`], bill_ids: [b2] }),
    ];
    const src = JSON.stringify([{ adapter: "wa-ofm-fiscal-notes", as_of: COUNTED }]);
    const ws = [
      { scope: "workspace", lines },
      { scope: "list", list_id: listId, name: "Tenants bills", lines },
    ];
    const tenants = [
      { scope: "client", lines: [...lines, line({ line: "no_note", bill_ids: [b3] })] },
      { scope: "client_lists", lines },
    ];
    for (const [client, rows] of [
      [null, ws],
      [c1, tenants],
      [c2, [{ scope: "client", lines: [] }, { scope: "client_lists", lines: [] }]],
    ] as const) {
      await c.query(
        `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
         values ($1, $2, 'fiscal', $3::jsonb, $4::jsonb, $5)`,
        [wsId, client, JSON.stringify(rows), src, COUNTED],
      );
    }
    for (const l of lines) {
      await c.query(
        `insert into core.fiscal_rollups (session_id, line, biennium, label, amount, note_count, bill_count, notes, bill_ids, computed_at)
         values ($1, $2, $3, $4, $5, $6, $7, $8::text[], $9::uuid[], $10)`,
        [sessionId, l.line, l.biennium, l.label, l.amount, l.notes.length, l.bill_ids.length, l.notes, l.bill_ids, COUNTED],
      );
    }
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await cleanup(t);
});

describe("fiscal roll-up", () => {
  it("offers the workspace, each list, each client, and each session to a member", async () => {
    const choices = await inWorkspace(owner.id, slug, async (tx) => scopeChoices(tx, await clients(tx)));
    expect(choices.slice(0, 4).map((c) => [c.kind, c.id])).toEqual([
      ["workspace", null],
      ["list", listId],
      ["client", c1],
      ["client", c2],
    ]);
    expect(choices.some((c) => c.kind === "session" && c.id === sessionId)).toBe(true);
  });

  it("reads each scope's precomputed lines", async () => {
    const [ws, list, client, session] = await inWorkspace(owner.id, slug, async (tx) => [
      await rollup(tx, "workspace", null),
      await rollup(tx, "list", listId),
      await rollup(tx, "client", c1),
      await rollup(tx, "session", sessionId),
    ]);
    expect(rollupTable(ws!.lines).totals.get("2027-29")?.amount).toBe(251141);
    expect(ws!.computedAt?.toISOString()).toBe(new Date(COUNTED).toISOString());
    expect(ws!.sources).toEqual([{ adapter: "wa-ofm-fiscal-notes", asOf: COUNTED }]);
    expect(list!.lines).toEqual(ws!.lines);
    // A member sees the client's whole holding, including a bill on no client list.
    expect(client!.lines.some((l) => l.line === "no_note")).toBe(true);
    expect(session!.lines.find((l) => l.line === "total")?.amount).toBe(251141);
    expect(session!.lines.find((l) => l.line === "not_parsed")?.bill_ids).toEqual([core.bills[1]!.id]);
  });

  it("gives a guest only their client's list lines", async () => {
    const r = await inWorkspace(guest.id, slug, async (tx) => ({
      choices: await scopeChoices(tx, await clients(tx)),
      own: await rollup(tx, "client", c1),
      other: await rollup(tx, "client", c2),
      ws: await rollup(tx, "workspace", null),
      list: await rollup(tx, "list", listId),
      session: await rollup(tx, "session", sessionId),
    }));
    expect(r.choices.map((c) => [c.kind, c.id])).toEqual([["client", c1]]);
    expect(r.own!.lines.some((l) => l.line === "no_note")).toBe(false);
    expect(r.other).toBeNull();
    expect(r.ws).toBeNull();
    expect(r.list).toBeNull();
    expect(r.session).toBeNull();
  });

  it("links every figure to its notes, with not parsed on its own line", async () => {
    const ws = (await inWorkspace(owner.id, slug, (tx) => rollup(tx, "workspace", null)))!;
    const html = renderToStaticMarkup(<FiscalRollupTables slug={slug} scope={ws} />);
    expect(html).toContain("$251,141");
    expect(html).toContain(notesHref(slug, { kind: "workspace", id: null, line: "total", biennium: "2027-29" }).replace(/&/g, "&amp;"));
    expect(html).toContain(
      notesHref(slug, { kind: "workspace", id: null, line: "fund", biennium: "2027-29", label: "General Fund-State 001-1" }).replace(/&/g, "&amp;"),
    );
    expect(html).toMatch(/data-line="not_parsed"><td>Not parsed<\/td><td class="num"><a [^>]*href="[^"]*line=not_parsed[^"]*">1<\/a>/);
    // Not parsed never shows as a dollar amount.
    expect(html).not.toContain("$0");
    const summary = renderToStaticMarkup(<FiscalSummary slug={slug} scope={ws} href={`/w/${slug}/insights/fiscal`} />);
    expect(summary).toContain("$251,141");
    expect(summary).toContain("Not parsed");
  });

  it("resolves a line's notes to their OFM pages", async () => {
    const notes = await inWorkspace(owner.id, slug, (tx) => notesBehind(tx, [`${PKG}:3`, `${PKG + 1}:7`, "junk"]));
    expect(notes.map((n) => [n.ref, n.identifier, n.agency, n.parseStatus])).toEqual([
      [`${PKG}:3`, "HB 1", "Department of Commerce", "parsed"],
      [`${PKG + 1}:7`, "HB 2", "Local Government", "needs_review"],
    ]);
    expect(notes[0]!.sourceUrl).toMatch(new RegExp(`packageID=${PKG}#page=3$`));
  });

  it("shows an empty scope as empty, not as zero", async () => {
    const r = (await inWorkspace(owner.id, slug, (tx) => rollup(tx, "client", c2)))!;
    const html = renderToStaticMarkup(<FiscalRollupTables slug={slug} scope={r} />);
    expect(html).toContain("No tracked bills here have a fiscal note.");
    expect(html).not.toContain("$");
  });
});
