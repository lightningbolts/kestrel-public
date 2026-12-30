// Amendment drafts through the web app's own data layer (K-17; spec section 16): create, autosave
// with the optimistic lock, plan and role gates, the client guest boundary, and rebase onto a new
// version. The core sections are written as the superuser, standing in for the text worker.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import {
  baseText,
  createDraft,
  draftableVersions,
  DraftError,
  draftComments,
  getDraft,
  listDrafts,
  rebaseDraft,
  saveSection,
  setDetails,
  setStatus,
} from "@/lib/data/drafts";
import { addClient } from "@/lib/data/members";
import { amendmentLines } from "@/lib/amend/language";
import {
  addMember,
  admin,
  cleanup,
  makeCore,
  makeUser,
  makeWorkspace,
  tag,
  type Core,
} from "./fixtures";

const t = tag();
const slug = `drafts-${t}`;
const teamSlug = `team-${t}`;
let core: Core;
let owner: { id: string };
let viewer: { id: string };
let guest: { id: string };
let other: { id: string };
let c1: string;
let c2: string;
let v2: string;
const sec: Record<string, string | undefined> = {};

const S1 = "AN ACT Relating to tenant protections; and amending RCW 59.18.030.";
const S2 =
  "Sec. 1. (1) A landlord must give 60 days' notice of a rent increase.\n(2) This section expires July 1, 2030.";
const S2_NEXT =
  "Sec. 1. (1) A landlord must give 60 days' notice of a rent increase.\n(2) A tenant may end the lease on 20 days' notice.";

/** Sections and printed lines for a version, written as the text worker would. */
async function writeText(
  versionId: string,
  sections: [string, string][],
  printed = true,
): Promise<string[]> {
  const c = await admin();
  try {
    const ids: string[] = [];
    const lines: number[][] = [];
    let at = 0;
    let line = 1;
    for (const [i, [heading, body]] of sections.entries()) {
      const r = await c.query<{ id: string }>(
        `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
         values ($1, $2, $3, $4, $5, $6) returning id`,
        [versionId, i, heading, body, at, at + body.length],
      );
      ids.push(r.rows[0]!.id);
      // One printed line per paragraph, all on page 1.
      let start = at;
      for (const para of body.split("\n")) {
        lines.push([line++, start, start + para.length]);
        start += para.length + 1;
      }
      at += body.length + 2;
    }
    // The line map is one row of arrays per version (decision 0050). A version read with no
    // margin numbers has none (decision 0077).
    if (!printed) return ids;
    await c.query(
      `insert into core.bill_version_line_maps (version_id, pages, lines, char_starts, char_ends)
       values ($1, $2, $3, $4, $5)`,
      [
        versionId,
        lines.map(() => 1),
        lines.map((l) => l[0]),
        lines.map((l) => l[1]),
        lines.map((l) => l[2]),
      ],
    );
    return ids;
  } finally {
    await c.end();
  }
}

async function setPlan(s: string, plan: string): Promise<void> {
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = $1 where slug = $2", [
      plan,
      s,
    ]);
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Olive");
  viewer = await makeUser(t, "Vera");
  guest = await makeUser(t, "Gus");
  other = await makeUser(t, "Otto");
  const wsId = await makeWorkspace(owner.id, slug, "Drafting firm");
  await makeWorkspace(owner.id, teamSlug, "Team plan firm");
  await setPlan(slug, "firm");
  await setPlan(teamSlug, "team");
  await inWorkspace(owner.id, slug, async (tx) => {
    c1 = await addClient(tx, "Tenants Union");
    c2 = await addClient(tx, "Landlord Association");
  });
  await addMember(viewer.id, wsId, "viewer");
  await addMember(guest.id, wsId, "guest", c1);
  await addMember(other.id, wsId, "editor");
  [sec.title, sec.one] = await writeText(core.versionId, [
    ["Title", S1],
    ["Sec. 1.", S2],
  ]);
  const c = await admin();
  try {
    const r = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'v2', 'Substitute', 2, 'https://example.test/shb1.pdf') returning id`,
      [core.bills[0]!.id],
    );
    v2 = r.rows[0]!.id;
  } finally {
    await c.end();
  }
  [sec.title2, sec.one2] = await writeText(v2, [
    ["Title", S1],
    ["Sec. 1.", S2_NEXT],
  ]);
});

afterAll(async () => {
  await cleanup(t);
});

describe("amendment drafts", () => {
  let draftId: string;

  it("creates a draft on a version with text, on the Firm plan only", async () => {
    draftId = await inWorkspace(owner.id, slug, (tx) =>
      createDraft(tx, {
        versionId: core.versionId,
        title: "Longer notice",
        clientId: c1,
      }),
    );
    const draft = await inWorkspace(owner.id, slug, (tx) =>
      getDraft(tx, draftId),
    );
    expect(draft).toMatchObject({
      title: "Longer notice",
      status: "drafting",
      clientName: "Tenants Union",
    });
    await expect(
      inWorkspace(owner.id, teamSlug, (tx) =>
        createDraft(tx, {
          versionId: core.versionId,
          title: "x",
          clientId: null,
        }),
      ),
    ).rejects.toThrow(/Firm plan/);
  });

  it("autosaves a section, refuses a stale save, and writes the amendment lines", async () => {
    const edited = S2.replace("60 days'", "90 days'");
    const saved = await inWorkspace(owner.id, slug, (tx) =>
      saveSection(tx, draftId, sec.one!, edited, S2),
    );
    expect(saved.ok).toBe(true);
    // A second editor still holding the base text gets the owner's text back, not an overwrite.
    const stale = await inWorkspace(other.id, slug, (tx) =>
      saveSection(tx, draftId, sec.one!, S2.replace("60", "30"), S2),
    );
    expect(stale).toMatchObject({ ok: false, conflict: true, theirs: edited });
    // Saving the same text twice is not a conflict.
    const again = await inWorkspace(other.id, slug, (tx) =>
      saveSection(tx, draftId, sec.one!, edited, S2),
    );
    expect(again.ok).toBe(true);

    const draft = (await inWorkspace(owner.id, slug, (tx) =>
      getDraft(tx, draftId),
    ))!;
    expect(draft.sections).toEqual({ [sec.one!]: edited });
    expect(draft.lastEditorName).toMatch(/^Olive/);
    const base = await inWorkspace(owner.id, slug, (tx) =>
      baseText(tx, draft.versionId),
    );
    const lines = amendmentLines(base.sections, base.lines, draft.sections);
    expect(lines.map((l) => l.text)).toEqual([
      'On page 1, line 2, after "must give" strike "60" and insert "90"',
    ]);

    // Putting the base text back removes the section from the draft.
    await inWorkspace(owner.id, slug, (tx) =>
      saveSection(tx, draftId, sec.one!, S2, edited),
    );
    expect(
      (await inWorkspace(owner.id, slug, (tx) => getDraft(tx, draftId)))!
        .sections,
    ).toEqual({});
    await inWorkspace(owner.id, slug, (tx) =>
      saveSection(tx, draftId, sec.one!, edited, S2),
    );
  });

  it("refuses a section from another version", async () => {
    await expect(
      inWorkspace(owner.id, slug, (tx) =>
        saveSection(tx, draftId, sec.one2!, "x", S2_NEXT),
      ),
    ).rejects.toThrow(DraftError);
  });

  it("lets a viewer read but not change a draft", async () => {
    const draft = await inWorkspace(viewer.id, slug, (tx) =>
      getDraft(tx, draftId),
    );
    expect(draft?.title).toBe("Longer notice");
    await expect(
      inWorkspace(viewer.id, slug, (tx) =>
        saveSection(tx, draftId, sec.one!, "x", S2),
      ),
    ).rejects.toThrow(/role/);
    await expect(
      inWorkspace(viewer.id, slug, (tx) => setStatus(tx, draftId, "sent")),
    ).rejects.toThrow(/role/);
  });

  it("shows a client guest only drafts shared with their client", async () => {
    const landlord = await inWorkspace(owner.id, slug, (tx) =>
      createDraft(tx, {
        versionId: core.versionId,
        title: "Landlord view",
        clientId: c2,
      }),
    );
    await inWorkspace(owner.id, slug, (tx) =>
      setStatus(tx, landlord, "client"),
    );
    expect(await inWorkspace(guest.id, slug, (tx) => listDrafts(tx))).toEqual(
      [],
    );
    expect(
      await inWorkspace(guest.id, slug, (tx) => getDraft(tx, draftId)),
    ).toBeNull();

    await inWorkspace(owner.id, slug, (tx) => setStatus(tx, draftId, "client"));
    const seen = await inWorkspace(guest.id, slug, (tx) => listDrafts(tx));
    expect(seen.map((d) => d.title)).toEqual(["Longer notice"]);
    expect(
      await inWorkspace(guest.id, slug, (tx) => getDraft(tx, landlord)),
    ).toBeNull();
    expect(
      await inWorkspace(guest.id, slug, (tx) => draftComments(tx, draftId)),
    ).toEqual([]);
    // Direct SQL as the guest, under row-level security, agrees.
    const rows = await inWorkspace(guest.id, slug, (tx) =>
      tx.client.query(
        "select title from app.amendment_drafts where workspace_id = $1",
        [tx.ws.id],
      ),
    );
    expect(rows.rows.map((r) => r.title)).toEqual(["Longer notice"]);

    // Moving the draft to another client takes it back from the first.
    await inWorkspace(owner.id, slug, (tx) =>
      setDetails(tx, draftId, { clientId: c2 }),
    );
    expect(await inWorkspace(guest.id, slug, (tx) => listDrafts(tx))).toEqual(
      [],
    );
    const moved = await inWorkspace(owner.id, slug, (tx) =>
      getDraft(tx, draftId),
    );
    expect(moved?.status).toBe("review");
  });

  it("rebases onto a new version and lists what did not carry over", async () => {
    const edited = S2.replace("60 days'", "90 days'").replace(
      "July 1, 2030",
      "July 1, 2032",
    );
    const current = (await inWorkspace(owner.id, slug, (tx) =>
      getDraft(tx, draftId),
    ))!.sections[sec.one!]!;
    await inWorkspace(owner.id, slug, (tx) =>
      saveSection(tx, draftId, sec.one!, edited, current),
    );
    const result = await inWorkspace(owner.id, slug, (tx) =>
      rebaseDraft(tx, draftId, v2),
    );
    expect(result.applied).toBe(1);
    expect(result.unresolved).toHaveLength(1);
    const draft = (await inWorkspace(owner.id, slug, (tx) =>
      getDraft(tx, draftId),
    ))!;
    expect(draft.versionId).toBe(v2);
    expect(draft.sections).toEqual({
      [sec.one2!]: S2_NEXT.replace("60 days'", "90 days'"),
    });
    const comments = await inWorkspace(owner.id, slug, (tx) =>
      draftComments(tx, draftId),
    );
    expect(comments.at(-1)?.body).toMatch(/did not apply[\s\S]*2030/);
  });
});

// Decision 0077: a version read with no margin numbers has no printed lines, so no amendment can
// cite page and line in it. It is not offered, and the server refuses it.
describe("a version with no printed lines", () => {
  let unnumbered: string;

  beforeAll(async () => {
    const c = await admin();
    try {
      const r = await c.query<{ id: string }>(
        `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
         values ($1, 'v3', 'Enrolled', 3, 'https://example.test/enrolled.pdf') returning id`,
        [core.bills[0]!.id],
      );
      unnumbered = r.rows[0]!.id;
    } finally {
      await c.end();
    }
    await writeText(
      unnumbered,
      [
        ["Title", S1],
        ["Sec. 1.", S2_NEXT],
      ],
      false,
    );
  });

  it("is not offered for a draft or a rebase", async () => {
    const ids = await inWorkspace(owner.id, slug, async (tx) =>
      (await draftableVersions(tx, core.bills[0]!.id)).map((v) => v.id),
    );
    expect(ids).toContain(v2);
    expect(ids).not.toContain(unnumbered);
  });

  it("refuses a new draft and a rebase onto it", async () => {
    await expect(
      inWorkspace(owner.id, slug, (tx) =>
        createDraft(tx, {
          versionId: unnumbered,
          title: "Enrolled",
          clientId: null,
        }),
      ),
    ).rejects.toThrow(/no printed line numbers/);
    const id = await inWorkspace(owner.id, slug, (tx) =>
      createDraft(tx, {
        versionId: core.versionId,
        title: "Rebase target",
        clientId: null,
      }),
    );
    await expect(
      inWorkspace(owner.id, slug, (tx) => rebaseDraft(tx, id, unnumbered)),
    ).rejects.toThrow(/no printed line numbers/);
  });
});
