// Writes a briefing to the clipboard (K-940, decision 0841): text/plain and text/html together where
// the browser allows it, plain text where it does not. The rich write gets promises, so the click
// that started it still counts as the reader's own gesture while the rows are read from the server.
import { briefingHeading, formatBriefing, type BriefingRow } from "@/lib/briefing";

export type BriefingAnswer = { rows: BriefingRow[]; list: string; asOf: string } | { error: string };
export type BriefingClipboard = { write?: (items: unknown[]) => Promise<void>; writeText?: (text: string) => Promise<void> };
type ItemCtor = new (items: Record<string, Promise<Blob> | Blob>) => unknown;

export type CopyOutcome = { ok: true; count: number } | { ok: false; message: string };

function asOfWords(iso: string): string {
  return new Date(iso).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" });
}

export async function copyBriefing(
  answer: Promise<BriefingAnswer>,
  clip: BriefingClipboard | null | undefined = typeof navigator === "undefined" ? undefined : (navigator.clipboard as unknown as BriefingClipboard | undefined),
  Item: ItemCtor | undefined = typeof ClipboardItem === "undefined" ? undefined : (ClipboardItem as unknown as ItemCtor),
): Promise<CopyOutcome> {
  const built = answer.then((a) => {
    if ("error" in a) throw new Error(a.error);
    return { ...formatBriefing(a.rows, briefingHeading(a.rows.length, a.list, asOfWords(a.asOf))), count: a.rows.length };
  });
  // A rejection is handled below; this keeps it from being reported as unhandled meanwhile.
  built.catch(() => undefined);
  if (clip?.write && Item) {
    try {
      await clip.write([
        new Item({
          "text/plain": built.then((b) => new Blob([b.text], { type: "text/plain" })),
          "text/html": built.then((b) => new Blob([b.html], { type: "text/html" })),
        }),
      ]);
      return { ok: true, count: (await built).count };
    } catch {
      // The rows may have failed, or the browser refused a rich write: the plain path below says which.
    }
  }
  let b: Awaited<typeof built>;
  try {
    b = await built;
  } catch (error) {
    return { ok: false, message: error instanceof Error ? error.message : "Could not read the bills." };
  }
  if (clip?.writeText) {
    try {
      await clip.writeText(b.text);
      return { ok: true, count: b.count };
    } catch {
      return { ok: false, message: "Could not copy the briefing." };
    }
  }
  return { ok: false, message: "This browser cannot copy to the clipboard." };
}
