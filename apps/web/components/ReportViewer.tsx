"use client";
// One report PDF in the workspace (K-466, decision 0519). The file comes from the authorized
// inline route and the browser's own PDF viewer draws it: no page is rendered in the request
// (AGENTS.md rule 24) and the file never leaves Kestrel. iOS Safari draws only a PDF's first page
// inside a frame, so narrow and touch screens get the whole file in its own tab instead (styles/controls.css).
//
// K-921, K-927: Firm workspace members and admins can check what client guests can see before
// sharing. The panel keeps the file on screen and spells that out, using the
// report's server-authorized sharing flag and client name: a workspace-only report has no client,
// an unshared client report cannot be seen by that client's guests, and a shared report is visible
// to that client's guests only. Internal notes, workspace-only positions, other clients, and
// reports not shared with their client are never shown to a guest.
import { useState } from "react";
import { formatDateTime } from "@/lib/format";
import { PdfCanvasViewer } from "./PdfCanvasViewer";

/** Only Firm members and admins (any non-guest role) may preview what a client guest sees (K-921). */
export function canPreviewAsClientGuest(
  plan: string | null | undefined,
  role: string | null | undefined,
): boolean {
  return plan === "firm" && Boolean(role) && role !== "guest";
}

export type GuestPreviewScope = "workspace-only" | "unshared" | "shared";

/** What a client guest can see of a report, from its server-authorized sharing metadata (K-921). */
export function guestPreviewScope(
  sharedWithClient: boolean | null | undefined,
  clientName: string | null | undefined,
): { scope: GuestPreviewScope; summary: string } {
  const client = clientName?.trim();
  if (!client) {
    return {
      scope: "workspace-only",
      summary: "This report is workspace-only: it has no client, so no client guest can see it.",
    };
  }
  if (!sharedWithClient) {
    return {
      scope: "unshared",
      summary: `This report is not shared with ${client} client guests, so they cannot see it.`,
    };
  }
  return {
    scope: "shared",
    summary: `This report is shared with ${client} client guests. They see this PDF and its place in the Reports list for ${client}.`,
  };
}

export function ReportViewer({
  slug,
  runId,
  name,
  at,
  readerRole,
  workspacePlan,
  sharedWithClient = false,
  clientName = null,
}: {
  slug: string;
  runId: string;
  name: string;
  at: Date | string;
  /** The signed-in member's workspace role, from the server-authorized loader. */
  readerRole?: string | null;
  /** The workspace plan, from the server-authorized loader. */
  workspacePlan?: string | null;
  /** Whether the report is shared with its client's guests, from `runFile`. */
  sharedWithClient?: boolean;
  /** The report's client name, or null for a workspace-only report, from `runFile`. */
  clientName?: string | null;
}) {
  const [preview, setPreview] = useState(false);
  const base = `/w/${slug}/reports/runs/${runId}`;
  const title = `${name}, PDF file`;
  const previewable = canPreviewAsClientGuest(workspacePlan, readerRole);
  const visibility = guestPreviewScope(sharedWithClient, clientName);
  return (
    <div className="pdf-view" data-guest-preview={preview ? "on" : undefined}>
      <div className="pdf-bar">
        <span className="note">PDF file, made {formatDateTime(at)}</span>
        <span className="row-forms">
          {previewable ? (
            <button
              type="button"
              className="btn small js-only pdf-guest-toggle"
              aria-pressed={preview}
              aria-controls="pdf-guest-preview"
              onClick={() => setPreview((on) => !on)}
            >
              What client guests can see
            </button>
          ) : null}
          <a className="btn pdf-newtab" href={`${base}/inline`} target="_blank" rel="noopener">
            Open in a new tab
          </a>
          <a className="btn primary" href={`${base}/file`} download="">
            Download
          </a>
        </span>
      </div>
      {previewable ? (
        <section
          id="pdf-guest-preview"
          className="pdf-guest-preview"
          aria-label="What client guests can see"
          data-guest-visibility={visibility.scope}
          hidden={!preview}
        >
          <p>{visibility.summary}</p>
          <p>Internal notes, workspace-only positions, other clients, and reports not shared with their client are not shown.</p>
        </section>
      ) : null}
      <PdfCanvasViewer src={`${base}/inline`} title={title} />
      <noscript>
        <iframe className="pdf-frame" src={`${base}/inline`} title={title} />
      </noscript>
      <div className="pdf-phone">
        <p>This screen shows a PDF better in its own tab.</p>
        <a className="btn primary" href={`${base}/inline`} target="_blank" rel="noopener">
          Open the PDF
        </a>
      </div>
      <p className="note">
        <a href={`/w/${slug}/reports`}>Back to reports</a>
      </p>
    </div>
  );
}
