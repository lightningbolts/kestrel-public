// K-452: a draft reads and saves its bill text without the printer's line-end hyphens. The
// stored section stays as the worker wrote it; the base text, the save's "no change" check, the
// conflict check, a draft saved before K-452, and the amendment lines all work on cleaned text.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { baseText, createDraft, getDraft, saveSection } from "@/lib/data/drafts";
import { amendmentLines } from "@/lib/amend/language";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k452-${t}`;
let core: Core;
let owner: { id: string };
let sectionId: string;
let draftId: string;

// Three printed lines as pdf_lines.extract joins them: the first two end in a broken word.
const LINES = ["Sec. 1. No federal funds are au-", "thorized for any sec-", "tion of this program, as authorized."];
const STORED = "Sec. 1. No federal funds are au-thorized for any sec-tion of this program, as authorized.";
const CLEAN = "Sec. 1. No federal funds are authorized for any section of this program, as authorized.";

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Olive");
  await makeWorkspace(owner.id, slug, "Drafting firm");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where slug = $1", [slug]);
    const r = await c.query<{ id: string }>(
      `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
       values ($1, 1, 'Sec. 1.', $2, 0, $3) returning id`,
      [core.versionId, STORED, STORED.length],
    );
    sectionId = r.rows[0]!.id;
    const starts: number[] = [];
    const ends: number[] = [];
    let at = 0;
    for (const l of LINES) {
      starts.push(at);
      ends.push(at + l.length);
      at += l.length; // a line-end hyphen joins the next line with no space
    }
    expect(at).toBe(STORED.length);
    await c.query(
      `insert into core.bill_version_line_maps (version_id, pages, lines, char_starts, char_ends)
       values ($1, $2, $3, $4, $5)`,
      [core.versionId, [1, 1, 1], [4, 5, 6], starts, ends],
    );
  } finally {
    await c.end();
  }
  draftId = await inWorkspace(owner.id, slug, (tx) =>
    createDraft(tx, { versionId: core.versionId, title: "Funds", clientId: null }),
  );
});

afterAll(async () => {
  await cleanup(t);
});

describe("draft text without line-end hyphens", () => {
  it("reads the base text cleaned, with the printed lines moved to match", async () => {
    const base = await inWorkspace(owner.id, slug, (tx) => baseText(tx, core.versionId));
    expect(base.sections.map((s) => s.body)).toEqual([CLEAN]);
    expect(base.lines.map((l) => CLEAN.slice(l.charStart, l.charEnd))).toEqual([
      "Sec. 1. No federal funds are au",
      "thorized for any sec",
      "tion of this program, as authorized.",
    ]);
    // The stored row is unchanged.
    const c = await admin();
    try {
      const r = await c.query("select body from core.bill_version_sections where id = $1", [sectionId]);
      expect(r.rows[0].body).toBe(STORED);
    } finally {
      await c.end();
    }
  });

  it("treats the cleaned base text as no change", async () => {
    const r = await inWorkspace(owner.id, slug, (tx) => saveSection(tx, draftId, sectionId, CLEAN, CLEAN));
    expect(r.ok).toBe(true);
    const draft = await inWorkspace(owner.id, slug, (tx) => getDraft(tx, draftId));
    expect(draft!.sections).toEqual({});
  });

  it("saves an edit, and cites the printed line across the cleaned break", async () => {
    const edited = CLEAN.replace("any section", "every section");
    const r = await inWorkspace(owner.id, slug, (tx) => saveSection(tx, draftId, sectionId, edited, CLEAN));
    expect(r.ok).toBe(true);
    const draft = (await inWorkspace(owner.id, slug, (tx) => getDraft(tx, draftId)))!;
    expect(draft.sections).toEqual({ [sectionId]: edited });
    const base = await inWorkspace(owner.id, slug, (tx) => baseText(tx, core.versionId));
    expect(amendmentLines(base.sections, base.lines, draft.sections).map((l) => l.text)).toEqual([
      'On page 1, line 5, after "authorized for" strike "any" and insert "every"',
    ]);
  });

  it("opens a draft saved from the stored text, and saves over it without a conflict", async () => {
    // A draft from before K-452 holds the stored text with the hyphens.
    const old = STORED.replace("au-thorized for any", "au-thorized for every");
    const c = await admin();
    try {
      await c.query("update app.amendment_drafts set sections = jsonb_build_object($2::text, $3::text) where id = $1", [
        draftId,
        sectionId,
        old,
      ]);
    } finally {
      await c.end();
    }
    const draft = (await inWorkspace(owner.id, slug, (tx) => getDraft(tx, draftId)))!;
    const base = await inWorkspace(owner.id, slug, (tx) => baseText(tx, core.versionId));
    expect(amendmentLines(base.sections, base.lines, draft.sections).map((l) => [l.page, l.line, l.text])).toEqual([
      [1, 5, 'On page 1, line 5, after "authorized for" strike "any" and insert "every"'],
    ]);
    // The editor shows it cleaned and sends that as the text it knows.
    const shown = CLEAN.replace("any section", "every section");
    const r = await inWorkspace(owner.id, slug, (tx) =>
      saveSection(tx, draftId, sectionId, shown.replace("every", "each"), shown),
    );
    expect(r.ok).toBe(true);
    // Putting the base back, from the stored text's point of view, removes the section.
    const back = await inWorkspace(owner.id, slug, (tx) =>
      saveSection(tx, draftId, sectionId, STORED, shown.replace("every", "each")),
    );
    expect(back.ok).toBe(true);
    expect((await inWorkspace(owner.id, slug, (tx) => getDraft(tx, draftId)))!.sections).toEqual({});
  });

  it("returns the other member's text cleaned in a conflict", async () => {
    const c = await admin();
    try {
      await c.query("update app.amendment_drafts set sections = jsonb_build_object($2::text, $3::text) where id = $1", [
        draftId,
        sectionId,
        STORED.replace("program", "plan"),
      ]);
    } finally {
      await c.end();
    }
    const r = await inWorkspace(owner.id, slug, (tx) =>
      saveSection(tx, draftId, sectionId, CLEAN.replace("program", "project"), CLEAN),
    );
    expect(r).toMatchObject({ ok: false, conflict: true, theirs: CLEAN.replace("program", "plan") });
  });
});
