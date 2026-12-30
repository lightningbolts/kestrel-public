// Amendment drafts (spec section 16; design spec section 8; K-17).
//
// A draft is workspace data in app.amendment_drafts: the bill version it started from, the
// edited text of each changed section (keyed by core.bill_version_sections.id), a status, a
// client, and an effect statement. Every query runs in inWorkspace (row-level security plus an
// explicit workspace_id filter, AGENTS.md rules 15 and 16). A client guest reads a draft only
// when it is shared with their client; the policy enforces that, and these queries say it again.
// Amendment drafting is a Firm feature (spec section 11): other plans can read drafts they
// already have, but cannot start or change one.
import type { WorkspaceTx } from "@/lib/db";
import type { BaseSection, PrintedLine } from "@/lib/amend/language";
import { rebaseSection, type Unresolved } from "@/lib/amend/rebase";
import { reflowBase, rejoin, sectionJoins } from "@/lib/text/reflow";
import { formatCount, plural } from "@/lib/format";
import { listedRole } from "@/lib/data/roles";
import { BILL_ROLL_CALLS, lastCastRoleSql } from "@/lib/data/votePage";

export const DRAFT_STATUSES = ["drafting", "review", "client", "sent"] as const;
export type DraftStatus = (typeof DRAFT_STATUSES)[number];

export const STATUS_LABELS: Record<DraftStatus, string> = {
  drafting: "Drafting",
  review: "In review",
  client: "Shared with client",
  sent: "Sent to a member's office",
};

export function isDraftStatus(v: unknown): v is DraftStatus {
  return (
    typeof v === "string" && (DRAFT_STATUSES as readonly string[]).includes(v)
  );
}

export class DraftError extends Error {}

/** Whether this member may start or change drafts: an editor or above, on the Firm plan. */
export function canDraft(ws: WorkspaceTx["ws"]): boolean {
  return ws.canEdit && ws.plan === "firm";
}

function requireDrafting(tx: WorkspaceTx): void {
  if (!tx.ws.canEdit)
    throw new DraftError("Your role does not allow this change.");
  if (tx.ws.plan !== "firm")
    throw new DraftError("Amendment drafting is part of the Firm plan.");
}

/** The guest condition for a query on app.amendment_drafts aliased `d`, with its parameters. */
function guestFilter(tx: WorkspaceTx, params: unknown[]): string {
  if (tx.ws.role !== "guest") return "";
  params.push(tx.ws.clientId);
  return ` and d.status = 'client' and d.client_id = $${params.length}`;
}

export type DraftRow = {
  id: string;
  title: string;
  status: DraftStatus;
  billId: string;
  identifier: string;
  versionLabel: string;
  clientName: string | null;
  updatedAt: Date;
  edited: number;
};

/** Drafts in the workspace (optionally for one bill or one client), newest first. */
export async function listDrafts(
  tx: WorkspaceTx,
  billId?: string,
  clientId?: string,
): Promise<DraftRow[]> {
  const params: unknown[] = [tx.ws.id];
  let where = "where d.workspace_id = $1";
  if (billId) {
    params.push(billId);
    where += ` and v.bill_id = $${params.length}`;
  }
  if (clientId) {
    params.push(clientId);
    where += ` and d.client_id = $${params.length}`;
  }
  where += guestFilter(tx, params);
  const { rows } = await tx.client.query<DraftRow>(
    `select d.id, d.title, d.status, v.bill_id as "billId", b.identifier, v.version_label as "versionLabel",
            c.name as "clientName", d.updated_at as "updatedAt",
            (select count(*)::int from jsonb_object_keys(d.sections)) as edited
       from app.amendment_drafts d
       join core.bill_versions v on v.id = d.bill_version_id
       join core.bills b on b.id = v.bill_id
       left join app.clients c on c.id = d.client_id
      ${where}
      order by d.updated_at desc`,
    params,
  );
  return rows;
}

export type Draft = {
  id: string;
  title: string;
  status: DraftStatus;
  clientId: string | null;
  clientName: string | null;
  effect: string | null;
  sections: Record<string, string>;
  authorName: string | null;
  lastEditorName: string | null;
  updatedAt: Date;
  versionId: string;
  versionLabel: string;
  versionNote: string | null;
  versionUrl: string;
  versionOrdinal: number;
  billId: string;
  identifier: string;
  billTitle: string;
  jurisdictionId: string;
  abbr: string;
};

export async function getDraft(
  tx: WorkspaceTx,
  draftId: string,
): Promise<Draft | null> {
  const params: unknown[] = [tx.ws.id, draftId];
  const guest = guestFilter(tx, params);
  const { rows } = await tx.client.query<Draft>(
    `select d.id, d.title, d.status, d.client_id as "clientId", c.name as "clientName", d.effect, d.sections,
            au.name as "authorName", d.updated_at as "updatedAt",
            v.id as "versionId", v.version_label as "versionLabel", v.note as "versionNote", v.url as "versionUrl",
            v.ordinal as "versionOrdinal", b.id as "billId", b.identifier,
            coalesce(b.short_title, b.title) as "billTitle", b.jurisdiction_id as "jurisdictionId", j.abbr
       from app.amendment_drafts d
       join core.bill_versions v on v.id = d.bill_version_id
       join core.bills b on b.id = v.bill_id
       join core.jurisdictions j on j.id = b.jurisdiction_id
       left join app.clients c on c.id = d.client_id
       left join app.users au on au.id = d.author_id
      where d.workspace_id = $1 and d.id = $2${guest}`,
    params,
  );
  const draft = rows[0];
  if (!draft) return null;
  // The last person to save a section. Guests cannot read revisions; they see the author.
  let lastEditorName = draft.authorName;
  if (tx.ws.role !== "guest") {
    const last = await tx.client.query<{ name: string | null }>(
      `select u.name from app.draft_revisions r join app.users u on u.id = r.author_id
        where r.workspace_id = $1 and r.draft_id = $2 order by r.created_at desc, r.id desc limit 1`,
      [tx.ws.id, draftId],
    );
    if (last.rows[0]) lastEditorName = last.rows[0].name;
  }
  return { ...draft, lastEditorName };
}

export type BaseSectionRow = BaseSection & {
  amendsCite: string | null;
  changeKind: string | null;
};

/**
 * A version's sections and printed lines: the draft's base text. The sections come without the
 * printer's line-end hyphens and the lines in the cleaned text's offsets (lib/text/reflow.ts,
 * K-452); the stored rows are read, never changed. Each section carries its rewrites, so a
 * draft's edited text is compared on the same cleaned text.
 */
export async function baseText(
  tx: WorkspaceTx,
  versionId: string,
): Promise<{ sections: BaseSectionRow[]; lines: PrintedLine[] }> {
  const sections = await tx.client.query<BaseSectionRow>(
    `select id, ordinal, heading, body, char_start as "charStart", amends_cite as "amendsCite",
            change_kind as "changeKind"
       from core.bill_version_sections where version_id = $1 order by ordinal`,
    [versionId],
  );
  const lines = await tx.client.query<PrintedLine>(
    `select page, line, char_start as "charStart", char_end as "charEnd"
       from core.bill_version_lines where version_id = $1 order by char_start`,
    [versionId],
  );
  return reflowBase(sections.rows, lines.rows);
}

/** Versions of a bill that have sections and printed lines, so a draft can start from them. An
 * amendment cites page and line, so a version read with no margin numbers (decision 0077) is not
 * offered. */
export async function draftableVersions(
  tx: WorkspaceTx,
  billId: string,
): Promise<
  { id: string; label: string; ordinal: number; versionDate: string | null }[]
> {
  const { rows } = await tx.client.query(
    `select v.id, v.version_label as label, v.ordinal, v.version_date as "versionDate"
       from core.bill_versions v
      where v.bill_id = $1 and v.removed_at is null
        and exists (select 1 from core.bill_version_sections s where s.version_id = v.id)
        and exists (select 1 from core.bill_version_lines l where l.version_id = v.id)
      order by v.ordinal, v.version_date nulls last`,
    [billId],
  );
  return rows;
}

/** A later version of the draft's bill with sections, the one to offer a rebase onto. */
export async function newerVersion(
  tx: WorkspaceTx,
  draft: Pick<Draft, "billId" | "versionId" | "versionOrdinal">,
): Promise<{ id: string; label: string } | null> {
  const versions = await draftableVersions(tx, draft.billId);
  const later = versions.filter(
    (v) => v.ordinal > draft.versionOrdinal && v.id !== draft.versionId,
  );
  const last = later[later.length - 1];
  return last ? { id: last.id, label: last.label } : null;
}

export async function createDraft(
  tx: WorkspaceTx,
  input: { versionId: string; title: string; clientId: string | null },
): Promise<string> {
  requireDrafting(tx);
  const title = input.title.trim();
  if (!title) throw new DraftError("Enter a title for the draft.");
  const ok = await tx.client.query(
    `select 1 from core.bill_version_sections s where s.version_id = $1
        and exists (select 1 from core.bill_version_lines l where l.version_id = s.version_id)
      limit 1`,
    [input.versionId],
  );
  if (ok.rowCount === 0) {
    throw new DraftError(
      "That version has no printed line numbers to draft an amendment against.",
    );
  }
  const { rows } = await tx.client.query<{ id: string }>(
    `insert into app.amendment_drafts (workspace_id, bill_version_id, client_id, title, author_id)
     values ($1, $2, $3, $4, $5) returning id`,
    [
      tx.ws.id,
      input.versionId,
      input.clientId,
      title.slice(0, 200),
      tx.ws.userId,
    ],
  );
  const id = rows[0]!.id;
  await tx.audit({
    action: "draft.created",
    targetType: "amendment_draft",
    targetId: id,
    after: { versionId: input.versionId, clientId: input.clientId, title },
  });
  return id;
}

export type SaveResult =
  | { ok: true; updatedAt: string }
  | { ok: false; conflict: true; theirs: string; updatedAt: string };

/**
 * Save one section (autosave). `known` is the section text this editor last loaded or saved.
 * The draft row is locked, and when someone else has saved a different text for the same
 * section since, the save is refused and their text comes back to merge (spec section 16).
 * Saves of other sections never conflict. updated_at moves on every save.
 */
export async function saveSection(
  tx: WorkspaceTx,
  draftId: string,
  sectionId: string,
  sent: string,
  sentKnown: string,
): Promise<SaveResult> {
  requireDrafting(tx);
  const { rows } = await tx.client.query<{
    current: string | null;
    base: string | null;
    charStart: number | null;
    lines: { charStart: number; charEnd: number }[] | null;
    status: DraftStatus;
  }>(
    // The section's printed lines say where its line-end hyphens are (K-452).
    `select d.sections ->> $3::text as current, s.body as base, s.char_start as "charStart", d.status,
            (select json_agg(json_build_object('charStart', l.char_start, 'charEnd', l.char_end))
               from core.bill_version_lines l
              where l.version_id = s.version_id
                and l.char_start between s.char_start and s.char_start + length(s.body)) as lines
       from app.amendment_drafts d
       left join core.bill_version_sections s on s.id = ($3::text)::uuid and s.version_id = d.bill_version_id
      where d.workspace_id = $1 and d.id = $2
      for update of d`,
    [tx.ws.id, draftId, sectionId],
  );
  const row = rows[0];
  if (!row)
    throw new DraftError("That draft is gone or you do not have access.");
  if (row.base === null)
    throw new DraftError(
      "That section is not part of this draft's bill version.",
    );
  // Every comparison is on cleaned text (K-452): the editor shows and sends the base without its
  // line-end hyphens, and a draft saved before then holds the stored text, which cleans the same.
  const joins = sectionJoins(row.base, row.charStart ?? 0, row.lines ?? []);
  const base = rejoin(row.base, joins);
  const text = rejoin(sent, joins);
  const known = rejoin(sentKnown, joins);
  const current = row.current === null ? base : rejoin(row.current, joins);
  if (current !== known && current !== text) {
    const at = await tx.client.query<{ updatedAt: Date }>(
      `select updated_at as "updatedAt" from app.amendment_drafts where workspace_id = $1 and id = $2`,
      [tx.ws.id, draftId],
    );
    return {
      ok: false,
      conflict: true,
      theirs: current,
      updatedAt: at.rows[0]!.updatedAt.toISOString(),
    };
  }
  // A section put back to the base text leaves the map, so `sections` holds only real edits.
  const update =
    text === base
      ? await tx.client.query<{ updatedAt: Date }>(
          `update app.amendment_drafts set sections = sections - $3::text, updated_at = clock_timestamp()
            where workspace_id = $1 and id = $2 returning updated_at as "updatedAt"`,
          [tx.ws.id, draftId, sectionId],
        )
      : await tx.client.query<{ updatedAt: Date }>(
          `update app.amendment_drafts
              set sections = jsonb_set(sections, array[$3::text], to_jsonb($4::text)), updated_at = clock_timestamp()
            where workspace_id = $1 and id = $2 returning updated_at as "updatedAt"`,
          [tx.ws.id, draftId, sectionId, text],
        );
  if (current !== text) {
    await tx.client.query(
      `insert into app.draft_revisions (workspace_id, draft_id, section_id, body, author_id)
       values ($1, $2, $3, $4, $5)`,
      [tx.ws.id, draftId, sectionId, text, tx.ws.userId],
    );
  }
  return { ok: true, updatedAt: update.rows[0]!.updatedAt.toISOString() };
}

export async function setStatus(
  tx: WorkspaceTx,
  draftId: string,
  status: DraftStatus,
): Promise<DraftStatus> {
  requireDrafting(tx);
  const { rows } = await tx.client.query<{
    before: DraftStatus;
    clientId: string | null;
  }>(
    `select status as before, client_id as "clientId" from app.amendment_drafts
      where workspace_id = $1 and id = $2 for update`,
    [tx.ws.id, draftId],
  );
  const row = rows[0];
  if (!row)
    throw new DraftError("That draft is gone or you do not have access.");
  if (status === "client" && !row.clientId)
    throw new DraftError("Pick a client before sharing the draft.");
  // Returns the status as stored, which the status menu shows (K-324).
  const saved = await tx.client.query<{ status: DraftStatus }>(
    `update app.amendment_drafts set status = $3, updated_at = clock_timestamp()
      where workspace_id = $1 and id = $2 returning status`,
    [tx.ws.id, draftId, status],
  );
  await tx.audit({
    action: "draft.status",
    targetType: "amendment_draft",
    targetId: draftId,
    before: { status: row.before },
    after: { status },
  });
  return saved.rows[0]!.status;
}

export async function setDetails(
  tx: WorkspaceTx,
  draftId: string,
  input: { title?: string; effect?: string; clientId?: string | null },
): Promise<void> {
  requireDrafting(tx);
  const sets: string[] = [];
  const params: unknown[] = [tx.ws.id, draftId];
  if (input.title !== undefined) {
    if (!input.title.trim())
      throw new DraftError("Enter a title for the draft.");
    params.push(input.title.trim().slice(0, 200));
    sets.push(`title = $${params.length}`);
  }
  if (input.effect !== undefined) {
    params.push(input.effect.trim() || null);
    sets.push(`effect = $${params.length}`);
  }
  if (input.clientId !== undefined) {
    params.push(input.clientId);
    sets.push(`client_id = $${params.length}`);
    // Moving a shared draft to another client (or none) takes it back from the first client.
    sets.push(
      `status = case when status = 'client' then 'review' else status end`,
    );
  }
  if (sets.length === 0) return;
  const r = await tx.client.query(
    `update app.amendment_drafts set ${sets.join(", ")}, updated_at = clock_timestamp()
      where workspace_id = $1 and id = $2`,
    params,
  );
  if (r.rowCount === 0)
    throw new DraftError("That draft is gone or you do not have access.");
}

export type Comment = {
  id: string;
  authorName: string | null;
  body: string;
  createdAt: Date;
};

export async function draftComments(
  tx: WorkspaceTx,
  draftId: string,
): Promise<Comment[]> {
  if (tx.ws.role === "guest") return []; // comments are internal (schema policy comments_read)
  const { rows } = await tx.client.query<Comment>(
    `select c.id, u.name as "authorName", c.body, c.created_at as "createdAt"
       from app.draft_comments c left join app.users u on u.id = c.author_id
      where c.workspace_id = $1 and c.draft_id = $2 order by c.created_at`,
    [tx.ws.id, draftId],
  );
  return rows;
}

export async function addComment(
  tx: WorkspaceTx,
  draftId: string,
  body: string,
): Promise<void> {
  if (!tx.ws.canEdit)
    throw new DraftError("Your role does not allow this change.");
  const text = body.trim();
  if (!text) throw new DraftError("Write a comment first.");
  await tx.client.query(
    `insert into app.draft_comments (workspace_id, draft_id, author_id, body)
     select $1, d.id, $3, $4 from app.amendment_drafts d where d.workspace_id = $1 and d.id = $2`,
    [tx.ws.id, draftId, tx.ws.userId, text.slice(0, 4000)],
  );
}

export type RebaseOutcome = {
  applied: number;
  unresolved: (Unresolved & { heading: string })[];
};

/**
 * Move a draft onto a newer version of its bill: each edited section's changes replay onto the
 * section with the same heading in the new version. Changes that no longer apply are returned
 * and also left as a comment on the draft, so a person can resolve them later.
 */
export async function rebaseDraft(
  tx: WorkspaceTx,
  draftId: string,
  toVersionId: string,
): Promise<RebaseOutcome> {
  requireDrafting(tx);
  const draft = await getDraft(tx, draftId);
  if (!draft)
    throw new DraftError("That draft is gone or you do not have access.");
  const target = await tx.client.query<{ label: string }>(
    "select version_label as label from core.bill_versions where id = $1 and bill_id = $2",
    [toVersionId, draft.billId],
  );
  if (!target.rows[0])
    throw new DraftError("That version is not part of this bill.");
  await tx.client.query(
    "select 1 from app.amendment_drafts where workspace_id = $1 and id = $2 for update",
    [tx.ws.id, draftId],
  );
  const oldBase = await baseText(tx, draft.versionId);
  const newBase = await baseText(tx, toVersionId);
  if (newBase.sections.length === 0)
    throw new DraftError("That version's text is not ready for drafting yet.");
  if (newBase.lines.length === 0) {
    throw new DraftError(
      "That version has no printed line numbers to draft an amendment against.",
    );
  }
  const sections: Record<string, string> = {};
  const outcome: RebaseOutcome = { applied: 0, unresolved: [] };
  for (const old of oldBase.sections) {
    const saved = draft.sections[old.id];
    if (saved === undefined) continue;
    const edited = rejoin(saved, old.joins);
    if (edited === old.body) continue;
    const next = newBase.sections.find((s) => s.heading === old.heading);
    const r = rebaseSection(old.body, edited, next?.body ?? "");
    outcome.applied += r.applied;
    outcome.unresolved.push(
      ...r.unresolved.map((u) => ({ ...u, heading: old.heading })),
    );
    if (next && r.applied > 0 && r.text !== next.body)
      sections[next.id] = r.text;
  }
  await tx.client.query(
    `update app.amendment_drafts set bill_version_id = $3, sections = $4::jsonb, updated_at = clock_timestamp()
      where workspace_id = $1 and id = $2`,
    [tx.ws.id, draftId, toVersionId, JSON.stringify(sections)],
  );
  await tx.audit({
    action: "draft.rebased",
    targetType: "amendment_draft",
    targetId: draftId,
    before: { versionId: draft.versionId },
    after: {
      versionId: toVersionId,
      applied: outcome.applied,
      unresolved: outcome.unresolved.length,
    },
  });
  if (outcome.unresolved.length > 0) {
    const list = outcome.unresolved
      .map((u) => {
        const what = u.deleted
          ? `strike "${u.deleted}"${u.inserted ? ` and insert "${u.inserted}"` : ""}`
          : `insert "${u.inserted}"`;
        return `- ${u.heading}: ${what} (near "${u.context.replace(/\s+/g, " ").trim()}")`;
      })
      .join("\n");
    await addComment(
      tx,
      draftId,
      `Moved from ${draft.versionLabel} to ${target.rows[0].label}. These changes did not apply and need a person:\n${list}`,
    );
  }
  return outcome;
}

/** The workspace's open clients, for the draft's client picker. */
export async function draftClients(
  tx: WorkspaceTx,
): Promise<{ id: string; name: string }[]> {
  if (tx.ws.role === "guest") return [];
  const { rows } = await tx.client.query<{ id: string; name: string }>(
    "select id, name from app.clients where workspace_id = $1 and archived_at is null order by name",
    [tx.ws.id],
  );
  return rows;
}

/**
 * How many guests a client has today (K-912, decision 0813): who reads a draft shared with that
 * client, for the status menu's confirm. Guests added later read it too; the line says so.
 */
export async function clientGuestCount(tx: WorkspaceTx, clientId: string): Promise<number> {
  const { rows } = await tx.client.query<{ n: number }>(
    "select count(*)::int as n from app.memberships where workspace_id = $1 and role = 'guest' and client_id = $2",
    [tx.ws.id, clientId],
  );
  return rows[0]?.n ?? 0;
}

export type Offerer = {
  id: string | null;
  name: string;
  party: string | null;
  district: string | null;
  reason: string;
};

/**
 * "Who could offer it" (technical spec section 16, design spec section 8): only members of the
 * chamber where the bill now sits (its latest action's chamber, K-600, audit W16). Sponsors who
 * changed sides on the bill's roll calls come first, then its prime and other sponsors, then the
 * members of the committee the bill was last referred to. A member in two groups is listed once.
 */
const SPONSOR_REASONS: Record<string, string> = {
  primary: "Prime sponsor",
  cosponsor: "Cosponsor",
  floor: "Floor sponsor",
};

export async function whoCouldOffer(
  tx: WorkspaceTx,
  billId: string,
): Promise<Offerer[]> {
  // The bill's current chamber: the chamber of its latest dated action. Null when no action names
  // one, and then every member stays listed as before.
  const { rows: currentRows } = await tx.client.query<{ chamber: string | null }>(
    `select (select a.chamber_id from core.bill_actions a
               where a.bill_id = $1 and a.removed_at is null and a.chamber_id is not null
               order by a.acted_on desc, a.ordinal desc limit 1) as chamber`,
    [billId],
  );
  const chamber = currentRows[0]?.chamber ?? null;
  const inChamber = (person: string) =>
    `($2::text is null or exists (select 1 from core.person_roles cr
        where cr.person_id = ${person} and cr.chamber_id = $2))`;
  const switched = (
    await tx.client.query<Omit<Offerer, "reason"> & { ayes: number; nays: number }>(
      // The bill's roll calls are read once; each member's party, district, and counts probe
      // their casts on those votes only (K-430, decision 0500).
      `with ${BILL_ROLL_CALLS},
       switched as (
         select s.person_id, p.full_name as name, p.sort_name
           from core.vote_changed_sides s join core.people p on p.id = s.person_id
          where s.bill_id = $1
          group by s.person_id, s.bill_id, p.full_name, p.sort_name
          order by p.sort_name
          limit 8)
       select w.person_id as id, w.name, f.party, f.district, t.ayes, t.nays
         from switched w
         left join lateral ${lastCastRoleSql("w.person_id")} f on true
         cross join lateral (
           select count(*) filter (where c.position = 'aye')::int as ayes,
                  count(*) filter (where c.position = 'nay')::int as nays
             from bill_votes v join core.vote_casts c on c.vote_id = v.id and c.person_id = w.person_id) t
         where ${inChamber("w.person_id")}
         order by w.sort_name`,
      [billId, chamber],
    )
  ).rows;
  const { rows } = await tx.client.query<Omit<Offerer, "reason"> & { kind: string }>(
    `select s.person_id as id, coalesce(p.full_name, s.name_raw) as name, r.party, d.code as district, s.kind
       from core.bill_sponsors s
       left join core.people p on p.id = s.person_id
       -- One role per sponsor (decision 0470).
       left join lateral ${listedRole("s.person_id")} r on true
       left join core.districts d on d.id = r.district_id
      where s.bill_id = $1 and s.removed_on is null and s.kind in ('primary', 'cosponsor', 'floor')
        and ${inChamber("s.person_id")}
      order by s.kind = 'primary' desc, s.ordinal
      limit 8`,
    [billId, chamber],
  );
  // The committee the bill was most recently referred to, if the source stored one.
  const committee = (
    await tx.client.query<Omit<Offerer, "reason">>(
      `with referral as (
         select a.committee_id from core.bill_actions a
          where a.bill_id = $1 and a.removed_at is null and a.committee_id is not null
          order by a.acted_on desc, a.ordinal desc limit 1)
       select cm.person_id as id, p.full_name as name, r.party, d.code as district
         from referral ref
         join core.committee_members cm on cm.committee_id = ref.committee_id
         join core.bills b on b.id = $1 and b.session_id = cm.session_id
         join core.people p on p.id = cm.person_id
         left join lateral ${listedRole("cm.person_id")} r on true
         left join core.districts d on d.id = r.district_id
        where (cm.end_date is null or cm.end_date > current_date)
        order by cm.role = 'chair' desc, p.sort_name
        limit 8`,
      [billId],
    )
  ).rows;
  const listed = new Set<string>();
  const once = (id: string | null) => {
    if (!id) return true;
    if (listed.has(id)) return false;
    listed.add(id);
    return true;
  };
  return [
    // Changed sides is a lean across the roll calls; the line states the Aye and Nay votes behind it.
    ...switched.map(({ ayes, nays, ...m }) => ({
      ...m,
      reason: `Voted Aye on ${plural(ayes, "roll call")}, Nay on ${formatCount(nays)}`,
    })),
    ...rows
      .filter((r) => once(r.id))
      .map(({ kind, ...r }) => ({ ...r, reason: SPONSOR_REASONS[kind] ?? "Cosponsor" })),
    ...committee.filter((m) => once(m.id)).map((m) => ({ ...m, reason: "Member of the committee" })),
  ];
}
