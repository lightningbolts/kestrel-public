// The latest files of one report, or of one draft's Word export (K-16). A ready PDF opens in the
// workspace viewer, with a separate Download (K-466, decision 0519); a Word or CSV file only
// downloads, since no viewer outside Kestrel may see a client's file. The rest show where the job stands.
import { FORMAT_LABELS, type RunRow } from "@/lib/data/reports";
import { formatDateTime } from "@/lib/format";

const STATUS: Record<RunRow["status"], string> = {
  queued: "Waiting",
  running: "Being made",
  done: "Ready",
  failed: "Could not be made",
};

export function RunList({ slug, runs, empty = "Not run yet." }: { slug: string; runs: RunRow[]; empty?: string }) {
  if (runs.length === 0) return <p className="note">{empty}</p>;
  return (
    <ul className="plain-list">
      {runs.map((r) => {
        const base = `/w/${slug}/reports/runs/${r.id}`;
        const label = `${FORMAT_LABELS[r.format]} file, ${formatDateTime(r.finishedAt ?? r.createdAt)}`;
        return (
          <li key={r.id}>
            {!r.ready ? (
              <span>
                {STATUS[r.status]}, requested {formatDateTime(r.createdAt)}
              </span>
            ) : (
              // Every ready file reads the same way: its label, then Download. Only a PDF has a
              // viewer; a Word or CSV file is a plain download (K-600, audit W18).
              <span className="run-file">
                {r.format === "pdf" ? <a href={base}>{label}</a> : label}{" "}
                <a href={`${base}/file`} download="">
                  Download
                </a>
              </span>
            )}
            {r.scheduledFor ? <span className="note"> (scheduled)</span> : null}
          </li>
        );
      })}
    </ul>
  );
}
