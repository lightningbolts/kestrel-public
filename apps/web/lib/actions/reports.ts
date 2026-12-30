"use server";
// Server actions for reports and the draft Word export (K-16). Each one runs behind middleware.ts
// (a session and a rate limit), looks up the user again, and does its work in inWorkspace. None
// renders anything: they only queue a render_report job (AGENTS.md rule 24).
import { revalidatePath } from "next/cache";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import { createReport, deleteReport, exportDraft, queueRun, ReportError } from "@/lib/data/reports";
import type { Settled } from "@/lib/inPlace";
import { settle } from "./settle";
import { live } from "@/lib/live/notify";

function text(form: FormData, key: string): string {
  const v = form.get(key);
  return typeof v === "string" ? v.trim() : "";
}

function all(form: FormData, key: string): string[] {
  return form.getAll(key).filter((v): v is string => typeof v === "string" && v !== "");
}

function message(error: unknown): string {
  if (error instanceof NotFound) return "That item is gone or you do not have access.";
  if (error instanceof ReportError) return error.message;
  if (error instanceof Error && /row-level security|permission denied/i.test(error.message)) {
    return "Your role does not allow this change.";
  }
  return "Something went wrong. Try again.";
}

type Outcome = { done: string } | { error: string };

/**
 * Back to the page: a success as ?done= (a toast), a refusal as ?error=, which the page shows in a
 * FormAlert that stays until the next submit (K-333, decision 0397). In place, the same words as a
 * toast or under the form (decision 0493).
 */
function back(slug: string, form: FormData | undefined, result: Outcome, path = "reports"): Settled {
  return settle(form, `/w/${slug}/${path}`, result);
}

export type CreatedReport = Settled & { id?: string };

export async function createReportAction(
  slug: string,
  form: FormData,
  options?: { returnId?: boolean },
): Promise<CreatedReport> {
  const userId = await requireUserId();
  let result: Outcome = { done: "Report saved" };
  let id: string | undefined;
  try {
    const changes = live();
    id = await inWorkspace(userId, slug, changes.bind((tx) =>
      createReport(tx, {
        name: text(form, "name"),
        kind: text(form, "kind"),
        format: text(form, "format"),
        schedule: text(form, "schedule"),
        clientId: text(form, "clientId"),
        shared: text(form, "shared") === "on",
        watchlists: all(form, "watchlist"),
        positions: all(form, "position"),
      })),
    );
    await changes.send("report");
  } catch (error) {
    result = { error: message(error) };
  }
  revalidatePath(`/w/${slug}/reports`);
  // The assistant's card asks for the id so it can queue the new report at once. The page's own
  // form keeps its toast or redirect (K-740).
  if (options?.returnId) {
    return "error" in result
      ? { ok: false, message: result.error }
      : { ok: true, message: result.done, ...(id ? { id } : {}) };
  }
  return back(slug, form, result);
}

export async function runReportAction(slug: string, reportId: string, form?: FormData): Promise<Settled> {
  const userId = await requireUserId();
  let result: Outcome = { done: "Report queued. It will be ready below in a minute or two." };
  try {
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) => queueRun(tx, reportId)));
    await changes.send("report", [reportId]);
  } catch (error) {
    result = { error: message(error) };
  }
  revalidatePath(`/w/${slug}/reports`);
  return back(slug, form, result);
}

export async function deleteReportAction(slug: string, reportId: string, form?: FormData): Promise<Settled> {
  const userId = await requireUserId();
  let result: Outcome = { done: "Report deleted" };
  try {
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) => deleteReport(tx, reportId)));
    await changes.send("report", [reportId]);
  } catch (error) {
    result = { error: message(error) };
  }
  revalidatePath(`/w/${slug}/reports`);
  return back(slug, form, result);
}

export async function exportDraftAction(slug: string, draftId: string, form?: FormData): Promise<Settled> {
  const userId = await requireUserId();
  let result: Outcome = { done: "Word file queued. It will be listed under Word export in a minute or two." };
  try {
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) => exportDraft(tx, draftId)));
    await changes.send("draft", [draftId]);
  } catch (error) {
    result = { error: message(error) };
  }
  revalidatePath(`/w/${slug}/drafts/${draftId}`);
  return back(slug, form, result, `drafts/${draftId}`);
}
