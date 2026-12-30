// Export one Ask Kestrel chat as Markdown (K-798), in the browser and with no server. The builder
// is pure so the exact text can be tested; the download is a Blob and an anchor with `download`.
import { chartMarkdown, type ChatChart } from "../chart";
import { EXPORT_COPY } from "./dialog-copy";

export type ExportSource = { href: string; label: string };

export type ExportTurn = {
  question: string;
  answer: string;
  sources?: ExportSource[] | null;
  charts?: readonly ChatChart[] | null;
};

/** The date half of the file name and the line under the title: yyyy-mm-dd, in UTC. */
export function exportDate(now: Date): string {
  return now.toISOString().slice(0, 10);
}

/** A safe file-name stem: lowercase ASCII words joined by hyphens, at most 60 characters. */
export function chatSlug(title: string): string {
  const slug = title
    .normalize("NFKD")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60)
    .replace(/-+$/g, "");
  return slug || "chat";
}

/** `<title-slug>-<yyyy-mm-dd>.md`. */
export function chatFileName(title: string, now: Date): string {
  return `${chatSlug(title)}-${exportDate(now)}.md`;
}

/**
 * The whole chat as Markdown: the title, one line with the export date, then each turn's question
 * and answer as stored, with a Sources list when the turn has one.
 */
export function chatMarkdown(title: string, turns: readonly ExportTurn[], now: Date): string {
  const parts = [`# ${title}`, `${EXPORT_COPY.date} ${exportDate(now)}.`];
  for (const turn of turns) {
    parts.push(`## ${EXPORT_COPY.you}`, turn.question, `## ${EXPORT_COPY.assistant}`, ...(turn.charts ?? []).map(chartMarkdown), turn.answer);
    const sources = turn.sources ?? [];
    if (sources.length > 0) {
      parts.push(`### ${EXPORT_COPY.sources}`, sources.map((source) => `- [${source.label}](${source.href})`).join("\n"));
    }
  }
  return `${parts.join("\n\n")}\n`;
}

/** Save a chat's Markdown through the browser's own download, with no share link or public URL. */
export function downloadChatFile(name: string, markdown: string): void {
  if (typeof document === "undefined" || typeof URL.createObjectURL !== "function") return;
  const url = URL.createObjectURL(new Blob([markdown], { type: "text/markdown;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
