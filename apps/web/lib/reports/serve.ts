// Serve one rendered report file to a member who may read it (K-16, docs/decisions/0021).
// Membership and the guest's client are checked twice: row-level security on app.report_runs
// and app.reports, and the workspace filter in runFile (AGENTS.md rules 15 and 16). Anyone else
// gets the same 404 as for a missing run, so an outsider learns nothing.
//
// K-466 (decision 0519): `inline` serves a PDF for the browser's own viewer, framed only by
// Kestrel's pages. Every other format downloads, whatever the caller asks for.
import { inWorkspace, NotFound } from "@/lib/db";
import { FRAME_HEADERS } from "@/lib/frameGuard";
import { MEDIA_TYPES, runFile } from "@/lib/data/reports";
import { reportStore } from "./store";

function notFound(): Response {
  return new Response("Not found", { status: 404, headers: { "content-type": "text/plain; charset=utf-8" } });
}

export async function serveRunFile(
  userId: string,
  slug: string,
  runId: string,
  { inline = false }: { inline?: boolean } = {},
): Promise<Response> {
  let file;
  try {
    file = await inWorkspace(userId, slug, (tx) => runFile(tx, runId), { readOnly: true });
  } catch (error) {
    if (error instanceof NotFound) return notFound();
    throw error;
  }
  if (!file) return notFound();
  const store = await reportStore();
  const stored = store ? await store.get(file.key) : null;
  if (!stored) return notFound();
  const disposition = inline && file.format === "pdf" ? "inline" : "attachment";
  const headers: Record<string, string> = {
    "content-type": MEDIA_TYPES[file.format],
    "content-disposition": `${disposition}; filename="${file.filename}"`,
    "cache-control": "private, no-store",
    "x-content-type-options": "nosniff",
    ...FRAME_HEADERS,
  };
  if (stored.size !== null) headers["content-length"] = String(stored.size);
  return new Response(stored.body as BodyInit, { status: 200, headers });
}
