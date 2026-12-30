// Workspace notes on bill text (K-194, decision 0282). A note sits on one place in one version: the
// printed page and line where the version prints them, and the words it was placed on (`quote`),
// which is the anchor for a version printed without line numbers (decision 0077). Notes are made
// and read from the version comparison on the workspace bill page and never reach a public page.
// Every read and write goes through the workspace transaction, so row-level security
// (app.text_annotations policies) and the workspace filter both apply (AGENTS.md rules 15 and 16).
import type { WorkspaceTx } from "@/lib/db";
import { quoteOf, type AnnotationPlace } from "@/lib/diffView";

export { placeKey, quoteOf, QUOTE_LIMIT, type AnnotationPlace } from "@/lib/diffView";

/** The longest note (the table's check). */
export const NOTE_LIMIT = 2000;

export type Annotation = {
  id: string;
  versionId: string;
  page: number | null;
  line: number | null;
  quote: string | null;
  body: string;
  authorName: string | null;
  createdAt: Date;
  /** The reader may delete it: their own note as an editor, or any note as an owner or admin. */
  canDelete: boolean;
};

export class AnnotationError extends Error {}

/** The workspace's notes on the versions of one bill, oldest first. None for a client guest. */
export async function billAnnotations(tx: WorkspaceTx, billId: string): Promise<Annotation[]> {
  if (tx.ws.role === "guest") return []; // notes are internal (policy text_annotations_read)
  const { rows } = await tx.client.query<Omit<Annotation, "canDelete"> & { authorId: string }>(
    `select a.id, a.version_id as "versionId", a.page, a.line, a.quote, a.body, a.author_id as "authorId",
            u.name as "authorName", a.created_at as "createdAt"
       from app.text_annotations a
       left join app.users u on u.id = a.author_id
      where a.workspace_id = $1 and a.bill_id = $2
      order by a.created_at, a.id`,
    [tx.ws.id, billId],
  );
  return rows.map(({ authorId, ...r }) => ({
    ...r,
    canDelete: tx.ws.canManage || (tx.ws.canEdit && authorId === tx.ws.userId),
  }));
}

/** Add a note on one place of a version of `billId`. Returns the new note's id. */
export async function addAnnotation(
  tx: WorkspaceTx,
  billId: string,
  place: AnnotationPlace,
  body: string,
): Promise<string> {
  if (!tx.ws.canEdit) throw new AnnotationError("Your role does not allow this change.");
  const text = body.trim();
  if (!text) throw new AnnotationError("This note is empty. Enter a note to save.");
  // Text over the limit is never cut (design spec section 7): the form keeps it and says so.
  if (text.length > NOTE_LIMIT) {
    throw new AnnotationError("This note is over 2,000 characters. Shorten it to save.");
  }
  const quote = place.quote ? quoteOf(place.quote) : null;
  if (!place.at && !quote) throw new AnnotationError("This change has no line number or text to attach a note to.");
  // The version must be this bill's; the insert writes nothing otherwise.
  const { rows } = await tx.client.query<{ id: string }>(
    `insert into app.text_annotations (workspace_id, bill_id, version_id, page, line, quote, author_id, body)
     select $1, v.bill_id, v.id, $4, $5, $6, $7, $8
       from core.bill_versions v
      where v.id = $3 and v.bill_id = $2 and v.removed_at is null
     returning id`,
    [tx.ws.id, billId, place.versionId, place.at?.[0] ?? null, place.at?.[1] ?? null, quote, tx.ws.userId, text],
  );
  const id = rows[0]?.id;
  if (!id) throw new AnnotationError("This bill version was removed, so the note could not be saved.");
  await tx.audit({ action: "text_annotation.created", targetType: "text_annotation", targetId: id, after: { billId, ...place, quote } });
  return id;
}

/** Delete one note. Row-level security lets an editor delete only their own; an admin any. */
export async function deleteAnnotation(tx: WorkspaceTx, id: string): Promise<boolean> {
  if (!tx.ws.canEdit) throw new AnnotationError("Your role does not allow this change.");
  const { rows } = await tx.client.query<{ id: string; body: string }>(
    "delete from app.text_annotations where workspace_id = $1 and id = $2 returning id, body",
    [tx.ws.id, id],
  );
  if (rows.length === 0) return false;
  await tx.audit({ action: "text_annotation.deleted", targetType: "text_annotation", targetId: id, before: { body: rows[0]!.body } });
  return true;
}
