// The browser's Confirm for an action card (K-739). The model never runs these: the reader's
// click calls the same server action the matching button calls, with the reader's own session, so
// plan and role checks, row-level security, the audit row and the rate limit all still apply.
//
// The card's arguments are checked when the server builds it and again by the action at Confirm.
// A tampered card that names another workspace's list therefore fails with the action's own error.
import { addAnnotationAction } from "@/lib/actions/annotations";
import { saveBillAlertAction } from "@/lib/actions/alerts";
import { createDraftForCardAction } from "@/lib/actions/proposalDrafts";
import { createReportAction, runReportAction } from "@/lib/actions/reports";
import { trackBillAction, untrackBillAction } from "@/lib/actions/track";
import { savePositionAction } from "@/lib/actions/workspace";
import { PROPOSAL_COPY } from "./proposal-copy";

/** The form field the Reports page's in-place Run now button sends (lib/inPlace). */
const IN_PLACE = "_inplace";

export type ProposalItemAction = {
  kind: string;
  label: string;
  args: Record<string, unknown>;
};

export type ProposalResult = {
  ok: boolean;
  message: string;
  undo?: boolean;
  navigate?: string;
  /**
   * An Undo held back because it would delete positions (K-912, decision 0813): the count the
   * reader must confirm, and the words that say so. Nothing was changed.
   */
  held?: { positions: number; detail: string };
};

function text(args: Record<string, unknown>, name: string): string {
  const value = args[name];
  return typeof value === "string" ? value : "";
}

function formOf(value: unknown): FormData {
  const form = new FormData();
  if (value === null || typeof value !== "object" || Array.isArray(value)) return form;
  for (const [key, raw] of Object.entries(value as Record<string, unknown>)) {
    if (Array.isArray(raw)) for (const item of raw) form.append(key, String(item));
    else if (raw !== null && raw !== undefined) form.set(key, String(raw));
  }
  return form;
}

/** K-846: Next's own words when a page outlives the build its server actions came from. */
const STALE_ACTION = /Server Action .* was not found on the server|failed-to-find-server-action/i;

function failed(error: unknown): ProposalResult {
  if (error instanceof Error && STALE_ACTION.test(error.message)) return { ok: false, message: PROPOSAL_COPY.stale };
  return { ok: false, message: error instanceof Error ? error.message : PROPOSAL_COPY.failed };
}

/** One checked row: call its action and report that action's own words. */
export async function runProposalItem(item: ProposalItemAction): Promise<ProposalResult> {
  try {
    const args = item.args;
    if (item.kind === "add_to_list") {
      const result = await trackBillAction(
        text(args, "slug"),
        text(args, "listId"),
        text(args, "billId"),
        text(args, "back"),
      );
      return { ok: result.ok, message: result.message, ...(result.ok ? { undo: true } : {}) };
    }
    if (item.kind === "position") {
      const fields = (args.fields ?? {}) as Record<string, unknown>;
      const form = formOf({
        ...fields,
        tags: Array.isArray(fields.tags) ? fields.tags.join(", ") : (fields.tags ?? ""),
        clientId: args.clientId ?? "",
      });
      const result = await savePositionAction(text(args, "slug"), text(args, "billId"), null, form);
      return { ok: result?.ok === true, message: result?.message ?? PROPOSAL_COPY.failed };
    }
    if (item.kind === "alert") {
      const setting = (args.form ?? {}) as Record<string, unknown>;
      const form = formOf(setting);
      // The form's switch is the checkbox's own value, "on".
      if (setting.on === true) form.set("on", "on");
      const result = await saveBillAlertAction(text(args, "slug"), text(args, "kind") as "list" | "bill", text(args, "id"), form);
      return { ok: result.ok, message: result.message };
    }
    if (item.kind === "note") {
      const form = formOf({
        versionId: args.versionId,
        body: args.body,
        page: args.page ?? "",
        line: args.line ?? "",
        quote: args.quote ?? "",
      });
      const result = await addAnnotationAction(text(args, "slug"), text(args, "billId"), undefined, form);
      return result.error
        ? { ok: false, message: result.error }
        : { ok: true, message: PROPOSAL_COPY.note_added };
    }
    if (item.kind === "draft") {
      const slug = text(args, "slug");
      const form = formOf({
        title: args.title,
        versionId: args.versionId,
        clientId: args.clientId ?? "",
      });
      const created = await createDraftForCardAction(slug, text(args, "billId"), form);
      if (created.error) return { ok: false, message: created.error };
      if (!created.id) return { ok: false, message: PROPOSAL_COPY.failed };
      return {
        ok: true,
        message: PROPOSAL_COPY.draft_created,
        navigate: `/w/${slug}/drafts/${created.id}`,
      };
    }
    if (item.kind === "report") {
      const slug = text(args, "slug");
      // The Reports page's own Run now button submits in place, so its action answers in place.
      const inPlace = new FormData();
      inPlace.set(IN_PLACE, "1");
      // A card can also name an existing report; the action still checks that it is this
      // workspace's, so a tampered card fails with its own words and writes nothing.
      const reportId = text(args, "reportId");
      if (reportId) {
        const run = await runReportAction(slug, reportId, inPlace);
        return { ok: run.ok, message: run.ok ? PROPOSAL_COPY.report_queued : run.message };
      }
      const form = formOf(args.form);
      const created = await createReportAction(slug, form, { returnId: true });
      if (!created.ok || !created.id) return { ok: false, message: created.message };
      const run = await runReportAction(slug, created.id, inPlace);
      return { ok: run.ok, message: run.ok ? PROPOSAL_COPY.report_queued : run.message };
    }
    return { ok: false, message: PROPOSAL_COPY.failed };
  } catch (error) {
    return failed(error);
  }
}

/**
 * Undo a row whose app already has an undo: a bill added to a list comes back off it. Like Track
 * this bill (K-912, decision 0813), taking a bill off its last list once it has positions waits
 * until the reader confirms the count: `dropPositions` is the count they confirmed.
 */
export async function undoProposalItem(item: ProposalItemAction, dropPositions?: string): Promise<ProposalResult> {
  if (item.kind !== "add_to_list") return { ok: false, message: PROPOSAL_COPY.failed };
  try {
    const args = item.args;
    const result = await untrackBillAction(
      text(args, "slug"),
      text(args, "listId"),
      text(args, "billId"),
      text(args, "back"),
      dropPositions,
    );
    return { ok: result.ok, message: result.message, ...(result.held ? { held: result.held } : {}) };
  } catch (error) {
    return failed(error);
  }
}
